"""
ReportLab PDF writer — assembles the enriched text PDF.

Output format is optimised for RAG chunking:
  - One output page per source page
  - Clear labeled sections (TITLE, SUMMARY, KEY POINTS, etc.)
  - Page boundary markers: [PAGE N of M] ... [END PAGE N]
  - All metadata fields present so downstream chunkers can split on headings

The resulting PDF is clean plain-text — no images — which is ideal for
Vertex AI RAG Engine corpus ingestion.
"""

import logging
from datetime import datetime, timezone
from typing import Optional

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    Flowable,
    HRFlowable,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
)

from pipeline.gemini_enricher import EnrichedPage
from pipeline.pdf_processor import PageData

logger = logging.getLogger(__name__)

PAGE_WIDTH, PAGE_HEIGHT = A4
MARGIN = 20 * mm


# ── Custom styles ─────────────────────────────────────────────────────────────

def _build_styles() -> dict:
    base = getSampleStyleSheet()

    return {
        "page_header": ParagraphStyle(
            "page_header",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=13,
            textColor=colors.HexColor("#1A1A2E"),
            spaceAfter=2,
        ),
        "section_label": ParagraphStyle(
            "section_label",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=9,
            textColor=colors.HexColor("#555555"),
            spaceBefore=8,
            spaceAfter=3,
        ),
        "body": ParagraphStyle(
            "body",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=9,
            leading=14,
            textColor=colors.black,
            spaceAfter=4,
        ),
        "bullet": ParagraphStyle(
            "bullet",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=9,
            leading=13,
            leftIndent=12,
            bulletIndent=0,
            spaceAfter=2,
        ),
        "mono": ParagraphStyle(
            "mono",
            parent=base["Normal"],
            fontName="Courier",
            fontSize=8,
            leading=12,
            textColor=colors.HexColor("#333333"),
            spaceAfter=4,
        ),
        "error": ParagraphStyle(
            "error",
            parent=base["Normal"],
            fontName="Helvetica-Oblique",
            fontSize=9,
            textColor=colors.HexColor("#CC0000"),
            spaceAfter=4,
        ),
        "meta": ParagraphStyle(
            "meta",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=8,
            textColor=colors.HexColor("#777777"),
            spaceAfter=2,
        ),
    }


# ── Helper to safely escape text for ReportLab XML rendering ─────────────────

def _safe(text: Optional[str], fallback: str = "") -> str:
    if not text:
        return fallback
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


# ── Build flowables for a single enriched page ────────────────────────────────

def _build_page_flowables(
    page: PageData,
    enriched: EnrichedPage,
    total_pages: int,
    source_filename: str,
    styles: dict,
) -> list:
    s = styles
    items = []

    # ── Page header ───────────────────────────────────────────────────────────
    items.append(
        Paragraph(
            f"[PAGE {page.page_number} of {total_pages}] — {_safe(source_filename)}",
            s["page_header"],
        )
    )
    items.append(HRFlowable(width="100%", thickness=1.5, color=colors.HexColor("#1A1A2E")))
    items.append(Spacer(1, 4))

    # ── Metadata block ────────────────────────────────────────────────────────
    title_text = _safe(enriched.page_title) or "(no title detected)"
    product_text = _safe(enriched.product_name) or "(not specified)"
    items.append(Paragraph(f"<b>TITLE:</b> {title_text}", s["meta"]))
    items.append(Paragraph(f"<b>PRODUCT:</b> {product_text}", s["meta"]))
    items.append(Paragraph(f"<b>TYPE:</b> {_safe(enriched.page_type)}", s["meta"]))
    items.append(Paragraph(f"<b>CONFIDENCE:</b> {_safe(enriched.confidence)}", s["meta"]))

    if enriched.keywords:
        kw = ", ".join(_safe(k) for k in enriched.keywords)
        items.append(Paragraph(f"<b>KEYWORDS:</b> {kw}", s["meta"]))

    items.append(HRFlowable(width="100%", thickness=0.5, color=colors.HexColor("#CCCCCC")))
    items.append(Spacer(1, 6))

    # ── Error notice (if enrichment failed) ───────────────────────────────────
    if enriched.enrichment_error:
        items.append(Paragraph("ENRICHMENT ERROR", s["section_label"]))
        items.append(Paragraph(_safe(enriched.enrichment_error), s["error"]))
        items.append(Spacer(1, 4))

    # ── Summary ───────────────────────────────────────────────────────────────
    if enriched.summary:
        items.append(Paragraph("SUMMARY", s["section_label"]))
        items.append(Paragraph(_safe(enriched.summary), s["body"]))

    # ── Key points ────────────────────────────────────────────────────────────
    if enriched.key_points:
        items.append(Paragraph("KEY POINTS", s["section_label"]))
        for pt in enriched.key_points:
            items.append(Paragraph(f"• {_safe(pt)}", s["bullet"]))

    # ── Technical specs ───────────────────────────────────────────────────────
    if enriched.technical_specs:
        items.append(Paragraph("TECHNICAL SPECIFICATIONS", s["section_label"]))
        for spec_name, spec_val in enriched.technical_specs.items():
            items.append(
                Paragraph(f"<b>{_safe(spec_name)}:</b> {_safe(str(spec_val))}", s["body"])
            )

    # ── Pricing ───────────────────────────────────────────────────────────────
    if enriched.pricing_info:
        items.append(Paragraph("PRICING", s["section_label"]))
        items.append(Paragraph(_safe(enriched.pricing_info), s["body"]))

    # ── Visual elements ───────────────────────────────────────────────────────
    if enriched.visual_elements:
        items.append(Paragraph("VISUAL ELEMENTS", s["section_label"]))
        items.append(Paragraph(_safe(enriched.visual_elements), s["body"]))

    # ── Full extracted text ───────────────────────────────────────────────────
    full_text = enriched.extracted_text or page.raw_text or "(no text extracted)"
    items.append(Paragraph("FULL TEXT CONTENT", s["section_label"]))
    # Split on newlines to preserve paragraph breaks
    for line in full_text.split("\n"):
        line = line.strip()
        if line:
            items.append(Paragraph(_safe(line), s["body"]))

    # ── End-of-page marker ────────────────────────────────────────────────────
    items.append(Spacer(1, 8))
    items.append(HRFlowable(width="100%", thickness=0.5, color=colors.HexColor("#CCCCCC")))
    items.append(Paragraph(f"[END PAGE {page.page_number}]", s["meta"]))
    items.append(PageBreak())

    return items


# ── Cover page ────────────────────────────────────────────────────────────────

def _build_cover_flowables(
    source_filename: str,
    total_pages: int,
    generated_at: str,
    styles: dict,
) -> list:
    s = styles
    return [
        Spacer(1, 30 * mm),
        Paragraph("MOVON — ENRICHED PRODUCT DOCUMENTATION", s["page_header"]),
        HRFlowable(width="100%", thickness=2, color=colors.HexColor("#1A1A2E")),
        Spacer(1, 8),
        Paragraph(f"<b>Source file:</b> {_safe(source_filename)}", s["body"]),
        Paragraph(f"<b>Total pages:</b> {total_pages}", s["body"]),
        Paragraph(f"<b>Generated:</b> {_safe(generated_at)}", s["body"]),
        Spacer(1, 8),
        Paragraph(
            "This document was generated by the Movon PDF Enrichment Pipeline. "
            "Each page of the source brochure has been analysed by Gemini multimodal AI "
            "and expanded with a structured summary, key points, technical specifications, "
            "pricing, visual element descriptions, and full extracted text. "
            "It is optimised for ingestion into the Vertex AI RAG Engine product corpus.",
            s["body"],
        ),
        PageBreak(),
    ]


# ── Main writer function ──────────────────────────────────────────────────────

def write_enriched_pdf(
    pages: list[PageData],
    enrichments: list[EnrichedPage],
    output_path: str,
    source_filename: str,
) -> str:
    """
    Create a structured plain-text PDF from enriched page data.

    Args:
        pages:           List of PageData from pdf_processor (for raw_text fallback).
        enrichments:     List of EnrichedPage from gemini_enricher (same length/order).
        output_path:     Local file path to write the output PDF.
        source_filename: Original PDF filename (embedded in headers and PDF metadata).

    Returns:
        output_path (same as input, for chaining).

    Raises:
        Exception: If ReportLab fails to write the PDF.
    """
    assert len(pages) == len(enrichments), (
        f"Page/enrichment count mismatch: {len(pages)} vs {len(enrichments)}"
    )

    styles = _build_styles()
    total_pages = len(pages)
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    doc = SimpleDocTemplate(
        output_path,
        pagesize=A4,
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=MARGIN,
        bottomMargin=MARGIN,
        title=f"Enriched: {source_filename}",
        author="Movon PDF Enrichment Pipeline",
        subject="Product documentation enriched for RAG corpus ingestion",
        creator="Gemini multimodal + ReportLab",
    )

    story: list[Flowable] = []

    # Cover page
    story.extend(_build_cover_flowables(source_filename, total_pages, generated_at, styles))

    # One content page per source page
    for page, enriched in zip(pages, enrichments):
        story.extend(
            _build_page_flowables(page, enriched, total_pages, source_filename, styles)
        )

    doc.build(story)
    logger.info("Enriched PDF written | path=%s | pages=%d", output_path, total_pages)
    return output_path
