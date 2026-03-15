"""
PDF Enrichment Pipeline
=======================
Processes product brochure PDFs from an input folder:

  1. Azure Document Intelligence  — extracts structured text, tables, layout per page
  2. PyMuPDF                      — renders each page as a PNG image
  3. Azure OpenAI GPT-4o Vision   — analyses image + Doc Intel text → structured JSON
  4. ReportLab                    — writes enriched PDF (one section per source page)
  5. JSON file                    — saves raw enrichment data

Output per brochure:
  output/<stem>_enriched.pdf
  output/<stem>_enriched.json

Usage:
  python enrich_pipeline.py                          # processes test_pipeline_data/
  python enrich_pipeline.py --input /path/to/folder  # custom input folder
  python enrich_pipeline.py --file mybrochure.pdf    # single file
"""

import argparse
import base64
import json
import logging
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import fitz  # PyMuPDF
from azure.ai.documentintelligence import DocumentIntelligenceClient
from azure.ai.documentintelligence.models import AnalyzeDocumentRequest
from azure.core.credentials import AzureKeyCredential
from dotenv import load_dotenv
from openai import AzureOpenAI
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    HRFlowable,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
)

# ── Setup ─────────────────────────────────────────────────────────────────────
load_dotenv()

# ── Parse non-standard .env lines (e.g. "KEY1, KEY2=value") ─────────────────
# dotenv skips lines with commas in the key name; we parse them manually so
# both aliases resolve correctly.
def _load_env_extras(env_file: Path = Path(".env")) -> None:
    if not env_file.exists():
        return
    import re
    pattern = re.compile(r'^([A-Z0-9_,\s]+)=(.+)$')
    with open(env_file) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            m = pattern.match(line)
            if not m:
                continue
            keys_raw, value = m.group(1), m.group(2).strip().strip('"')
            keys = [k.strip() for k in keys_raw.split(",") if k.strip()]
            if len(keys) > 1:            # only handle the multi-alias lines
                for k in keys:
                    os.environ.setdefault(k, value)

_load_env_extras()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger(__name__)

PAGE_DPI = 150          # PNG render resolution (higher = better vision results, more tokens)
MAX_RETRIES = 3         # GPT-4o retries per page
RETRY_BACKOFF = 2.0     # seconds (exponential)


# ─────────────────────────────────────────────────────────────────────────────
# Clients (lazy singletons)
# ─────────────────────────────────────────────────────────────────────────────

def _doc_intel_client() -> DocumentIntelligenceClient:
    endpoint = os.environ["AZURE_DOC_INTEL_ENDPOINT"].rstrip("/")
    key      = os.environ["AZURE_DOC_INTEL_KEY"]
    return DocumentIntelligenceClient(endpoint, AzureKeyCredential(key))


def _openai_client() -> AzureOpenAI:
    # .env uses non-standard "AZURE_API_KEY, LLM_APIKEY=..." syntax so dotenv
    # can only parse the second name in the pair. Fall back through alternatives.
    api_key = (
        os.environ.get("LLM_APIKEY")
        or os.environ.get("AZURE_OPENAI_API_KEY")
        or os.environ.get("AZURE_API_KEY")
        or ""
    ).strip().strip('"')

    endpoint = (
        os.environ.get("LLM_ENDPOINT")
        or os.environ.get("AZURE_OPENAI_ENDPOINT")
        or os.environ.get("AZURE_API_BASE")
        or ""
    ).strip().strip('"')

    if not api_key or not endpoint:
        raise EnvironmentError(
            "Azure OpenAI credentials not found. "
            "Set LLM_APIKEY and LLM_ENDPOINT in your .env file."
        )

    return AzureOpenAI(
        azure_endpoint=endpoint,
        api_key=api_key,
        api_version=os.getenv("AZURE_OPENAI_API_VERSION", "2024-02-01"),
    )


# ─────────────────────────────────────────────────────────────────────────────
# Step 1 — Azure Document Intelligence
# ─────────────────────────────────────────────────────────────────────────────

def extract_with_doc_intel(pdf_path: Path) -> dict[int, str]:
    """
    Run Azure Document Intelligence (prebuilt-layout) on the PDF.
    Returns a dict mapping page_number (1-indexed) → extracted text block.
    Includes tables rendered as markdown, paragraphs, and key-value pairs.
    """
    log.info("  [Doc Intel] Analysing %s ...", pdf_path.name)
    client = _doc_intel_client()

    with open(pdf_path, "rb") as f:
        pdf_bytes = f.read()

    poller = client.begin_analyze_document(
        "prebuilt-layout",
        AnalyzeDocumentRequest(bytes_source=pdf_bytes),
    )
    result = poller.result()

    page_texts: dict[int, list[str]] = {}

    # Paragraphs
    for para in result.paragraphs or []:
        for region in para.bounding_regions or []:
            pn = region.page_number
            page_texts.setdefault(pn, []).append(para.content)

    # Tables — render as simple markdown
    for table in result.tables or []:
        for region in table.bounding_regions or []:
            pn = region.page_number
            rows: dict[int, dict[int, str]] = {}
            for cell in table.cells or []:
                rows.setdefault(cell.row_index, {})[cell.column_index] = cell.content
            lines = []
            for ri in sorted(rows):
                cols = rows[ri]
                lines.append(" | ".join(cols.get(ci, "") for ci in sorted(cols)))
            page_texts.setdefault(pn, []).append("[TABLE]\n" + "\n".join(lines))

    # Merge into one string per page
    return {pn: "\n\n".join(blocks) for pn, blocks in page_texts.items()}


# ─────────────────────────────────────────────────────────────────────────────
# Step 2 — PyMuPDF page render
# ─────────────────────────────────────────────────────────────────────────────

def render_pages(pdf_path: Path, dpi: int = PAGE_DPI) -> list[tuple[int, bytes]]:
    """
    Render every page of the PDF as a PNG.
    Returns list of (page_number 1-indexed, png_bytes).
    """
    log.info("  [PyMuPDF] Rendering pages at %d DPI ...", dpi)
    doc = fitz.open(str(pdf_path))
    pages = []
    scale = dpi / 72.0
    mat = fitz.Matrix(scale, scale)
    for i in range(len(doc)):
        pix = doc[i].get_pixmap(matrix=mat, alpha=False)
        pages.append((i + 1, pix.tobytes("png")))
    doc.close()
    return pages


# ─────────────────────────────────────────────────────────────────────────────
# Step 3 — GPT-4o Vision enrichment
# ─────────────────────────────────────────────────────────────────────────────

_SYSTEM = (
    "You are a product documentation analyst. "
    "You extract structured information from product brochure pages for a RAG knowledge base. "
    "Always respond with valid JSON only — no markdown fences, no commentary."
)

_PROMPT = """Analyse this product brochure page. You have:
1. The rendered page image (primary — trust this for visuals, layout, logos, diagrams)
2. Azure Document Intelligence extracted text (supplementary — may have OCR artefacts)

Return ONLY a JSON object with these fields:
{{
  "page_title": "<headline or null>",
  "product_name": "<product name or null>",
  "page_type": "<cover|overview|features|specs|pricing|promotion|contact|other>",
  "summary": "<2-4 sentences for a knowledge base — include all facts, numbers, claims>",
  "key_points": ["<point>"],
  "technical_specs": {{"<name>": "<value>"}},
  "pricing_info": "<pricing text or null>",
  "promotion_info": "<any promo, discount, offer visible or null>",
  "visual_description": "<what images, diagrams, icons show>",
  "full_text": "<all readable text cleaned and ordered — preserve product names, numbers exactly>",
  "keywords": ["<keyword>"]
}}

Document Intelligence text (may be incomplete):
---
{doc_intel_text}
---
Return ONLY valid JSON."""


def enrich_page_with_gpt(
    page_num: int,
    png_bytes: bytes,
    doc_intel_text: str,
    client: AzureOpenAI,
    deployment: str,
) -> dict:
    """
    Send page image + Doc Intel text to GPT-4o Vision.
    Returns parsed JSON dict. On failure after retries, returns error dict.
    """
    b64 = base64.b64encode(png_bytes).decode()
    image_url = f"data:image/png;base64,{b64}"
    prompt = _PROMPT.format(doc_intel_text=doc_intel_text or "(none extracted)")

    messages = [
        {"role": "system", "content": _SYSTEM},
        {
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": image_url, "detail": "high"}},
                {"type": "text", "text": prompt},
            ],
        },
    ]

    last_err = ""
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            t0 = time.time()
            resp = client.chat.completions.create(
                model=deployment,
                messages=messages,
                max_completion_tokens=2048,
                response_format={"type": "json_object"},
            )
            elapsed = round(time.time() - t0, 2)
            content = (resp.choices[0].message.content or "").strip()
            if not content:
                # Model returned empty body (e.g. image-only cover page)
                data = {
                    "page_type": "visual_only",
                    "summary": "Page is primarily visual with minimal extractable text.",
                    "full_text": doc_intel_text or "",
                    "key_points": [], "technical_specs": {}, "keywords": [],
                }
            else:
                data = json.loads(content)
            data["page_number"] = page_num
            data["_tokens"] = resp.usage.total_tokens if resp.usage else 0
            log.info("    Page %d enriched in %.2fs (%d tokens)", page_num, elapsed, data["_tokens"])
            return data
        except Exception as e:
            last_err = str(e)
            log.warning("    Page %d attempt %d failed: %s", page_num, attempt, e)
            if attempt < MAX_RETRIES:
                time.sleep(RETRY_BACKOFF ** attempt)

    log.error("    Page %d failed after %d attempts", page_num, MAX_RETRIES)
    return {
        "page_number": page_num,
        "page_type": "error",
        "summary": "",
        "full_text": doc_intel_text,
        "_error": last_err,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Step 4 — ReportLab PDF writer
# ─────────────────────────────────────────────────────────────────────────────

def _safe(v, fallback="") -> str:
    if not v:
        return fallback
    return str(v).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _styles() -> dict:
    base = getSampleStyleSheet()
    return {
        "h": ParagraphStyle("h", parent=base["Normal"], fontName="Helvetica-Bold",
                             fontSize=12, textColor=colors.HexColor("#1A1A2E"), spaceAfter=2),
        "label": ParagraphStyle("label", parent=base["Normal"], fontName="Helvetica-Bold",
                                fontSize=8, textColor=colors.HexColor("#555555"),
                                spaceBefore=6, spaceAfter=2),
        "body": ParagraphStyle("body", parent=base["Normal"], fontName="Helvetica",
                               fontSize=9, leading=13, spaceAfter=3),
        "bullet": ParagraphStyle("bullet", parent=base["Normal"], fontName="Helvetica",
                                 fontSize=9, leading=13, leftIndent=10, spaceAfter=2),
        "meta": ParagraphStyle("meta", parent=base["Normal"], fontName="Helvetica",
                               fontSize=8, textColor=colors.HexColor("#777777"), spaceAfter=2),
        "err": ParagraphStyle("err", parent=base["Normal"], fontName="Helvetica-Oblique",
                              fontSize=9, textColor=colors.red, spaceAfter=3),
    }


def _page_flowables(enriched: dict, total: int, filename: str, s: dict) -> list:
    pn = enriched.get("page_number", "?")
    items = [
        Paragraph(f"[PAGE {pn} of {total}]  {_safe(filename)}", s["h"]),
        HRFlowable(width="100%", thickness=1.5, color=colors.HexColor("#1A1A2E")),
        Spacer(1, 3),
        Paragraph(f"<b>TITLE:</b> {_safe(enriched.get('page_title'), '—')}", s["meta"]),
        Paragraph(f"<b>PRODUCT:</b> {_safe(enriched.get('product_name'), '—')}", s["meta"]),
        Paragraph(f"<b>TYPE:</b> {_safe(enriched.get('page_type'))}", s["meta"]),
    ]
    kw = enriched.get("keywords") or []
    if kw:
        items.append(Paragraph(f"<b>KEYWORDS:</b> {_safe(', '.join(kw))}", s["meta"]))

    items.append(HRFlowable(width="100%", thickness=0.4, color=colors.HexColor("#CCCCCC")))
    items.append(Spacer(1, 4))

    if enriched.get("_error"):
        items.append(Paragraph("ENRICHMENT ERROR", s["label"]))
        items.append(Paragraph(_safe(enriched["_error"]), s["err"]))

    if enriched.get("summary"):
        items += [Paragraph("SUMMARY", s["label"]), Paragraph(_safe(enriched["summary"]), s["body"])]

    if enriched.get("promotion_info"):
        items += [Paragraph("PROMOTION", s["label"]), Paragraph(_safe(enriched["promotion_info"]), s["body"])]

    if enriched.get("key_points"):
        items.append(Paragraph("KEY POINTS", s["label"]))
        for pt in enriched["key_points"]:
            items.append(Paragraph(f"• {_safe(pt)}", s["bullet"]))

    if enriched.get("technical_specs"):
        items.append(Paragraph("TECHNICAL SPECIFICATIONS", s["label"]))
        for k, v in enriched["technical_specs"].items():
            items.append(Paragraph(f"<b>{_safe(k)}:</b> {_safe(str(v))}", s["body"]))

    if enriched.get("pricing_info"):
        items += [Paragraph("PRICING", s["label"]), Paragraph(_safe(enriched["pricing_info"]), s["body"])]

    if enriched.get("visual_description"):
        items += [Paragraph("VISUALS", s["label"]), Paragraph(_safe(enriched["visual_description"]), s["body"])]

    full = enriched.get("full_text") or ""
    if full:
        items.append(Paragraph("FULL TEXT CONTENT", s["label"]))
        for line in full.split("\n"):
            line = line.strip()
            if line:
                items.append(Paragraph(_safe(line), s["body"]))

    items += [
        Spacer(1, 6),
        HRFlowable(width="100%", thickness=0.4, color=colors.HexColor("#CCCCCC")),
        Paragraph(f"[END PAGE {pn}]", s["meta"]),
        PageBreak(),
    ]
    return items


def write_pdf(enriched_pages: list[dict], output_path: Path, source_name: str) -> None:
    s = _styles()
    total = len(enriched_pages)
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    doc = SimpleDocTemplate(
        str(output_path), pagesize=A4,
        leftMargin=20*mm, rightMargin=20*mm, topMargin=20*mm, bottomMargin=20*mm,
        title=f"Enriched: {source_name}",
        author="Movon PDF Enrichment Pipeline",
        subject="RAG corpus enrichment",
    )

    story = [
        Spacer(1, 25*mm),
        Paragraph("MOVON — ENRICHED PRODUCT DOCUMENTATION", s["h"]),
        HRFlowable(width="100%", thickness=2, color=colors.HexColor("#1A1A2E")),
        Spacer(1, 6),
        Paragraph(f"<b>Source:</b> {_safe(source_name)}", s["body"]),
        Paragraph(f"<b>Pages:</b> {total}", s["body"]),
        Paragraph(f"<b>Generated:</b> {generated}", s["body"]),
        Spacer(1, 6),
        Paragraph(
            "Each page of the source brochure has been analysed by Azure Document Intelligence "
            "and GPT-4o Vision. Output is structured for Vertex AI RAG Engine corpus ingestion.",
            s["body"],
        ),
        PageBreak(),
    ]

    for page in enriched_pages:
        story.extend(_page_flowables(page, total, source_name, s))

    doc.build(story)
    log.info("  [PDF] Written → %s", output_path.name)


# ─────────────────────────────────────────────────────────────────────────────
# Main pipeline
# ─────────────────────────────────────────────────────────────────────────────

def process_pdf(pdf_path: Path, output_dir: Path, oai_client: AzureOpenAI, deployment: str) -> bool:
    stem = pdf_path.stem
    out_pdf  = output_dir / f"{stem}_enriched.pdf"
    out_json = output_dir / f"{stem}_enriched.json"

    log.info("─" * 60)
    log.info("Processing: %s", pdf_path.name)

    # Skip if already done
    if out_pdf.exists() and out_json.exists():
        log.info("  Already enriched — skipping.")
        return True

    try:
        # Step 1 — Doc Intel
        page_texts = extract_with_doc_intel(pdf_path)

        # Step 2 — Render pages
        rendered = render_pages(pdf_path)
        total_pages = len(rendered)
        log.info("  %d pages to enrich", total_pages)

        # Step 3 — GPT-4o Vision per page
        enriched_pages = []
        for page_num, png_bytes in rendered:
            doc_text = page_texts.get(page_num, "")
            enriched = enrich_page_with_gpt(page_num, png_bytes, doc_text, oai_client, deployment)
            enriched_pages.append(enriched)

        # Step 4 — Write PDF
        write_pdf(enriched_pages, out_pdf, pdf_path.name)

        # Step 5 — Write JSON
        output_data = {
            "source_file": pdf_path.name,
            "total_pages": total_pages,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "pages": enriched_pages,
        }
        with open(out_json, "w", encoding="utf-8") as f:
            json.dump(output_data, f, ensure_ascii=False, indent=2)
        log.info("  [JSON] Written → %s", out_json.name)

        return True

    except Exception as e:
        log.error("  FAILED: %s", e, exc_info=True)
        return False


def run(input_path: Optional[Path], input_folder: Path, output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)

    # Resolve which files to process
    if input_path:
        pdfs = [input_path] if input_path.exists() else []
    else:
        pdfs = sorted(input_folder.glob("*.pdf"))

    if not pdfs:
        log.error("No PDF files found.")
        sys.exit(1)

    log.info("Found %d PDF(s) to process", len(pdfs))

    # Init Azure OpenAI client once
    deployment = (
        os.getenv("AZURE_OPENAI_DEPLOYMENT")
        or os.getenv("LLM_AZURE")
        or "gpt-4o"
    ).strip().strip('"')
    oai_client = _openai_client()
    log.info("Using deployment: %s", deployment)

    results = {"ok": 0, "fail": 0}
    for pdf in pdfs:
        ok = process_pdf(pdf, output_dir, oai_client, deployment)
        if ok:
            results["ok"] += 1
        else:
            results["fail"] += 1

    log.info("=" * 60)
    log.info("Done — %d succeeded, %d failed", results["ok"], results["fail"])
    log.info("Output folder: %s", output_dir)


# ─────────────────────────────────────────────────────────────────────────────
# Entry point
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    BASE = Path(__file__).parent

    parser = argparse.ArgumentParser(description="Movon PDF Enrichment Pipeline")
    parser.add_argument(
        "--input", type=Path, default=None,
        help="Single PDF file to process (overrides --folder)",
    )
    parser.add_argument(
        "--folder", type=Path,
        default=BASE / "test_pipeline_data",
        help="Folder of PDFs to process (default: test_pipeline_data/)",
    )
    parser.add_argument(
        "--output", type=Path,
        default=BASE / "test_pipeline_data" / "output",
        help="Output folder (default: test_pipeline_data/output/)",
    )
    args = parser.parse_args()

    run(
        input_path=args.input,
        input_folder=args.folder,
        output_dir=args.output,
    )
