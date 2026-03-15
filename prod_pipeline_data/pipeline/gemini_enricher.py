"""
Azure OpenAI enricher — per-page structured JSON extraction.

Sends each page as:
  - PNG image (base64 data URL) — primary signal: captures visual layout,
    diagrams, text-in-images, brand elements, slide hierarchy
  - Raw extracted text (supplementary signal — may be sparse for image slides)

Uses the Azure OpenAI chat completions API with a vision-capable model
(gpt-4o or gpt-4o-mini) via the openai SDK pointed at your Azure endpoint.

Environment variables consumed:
  AZURE_OPENAI_ENDPOINT    — e.g. https://<resource>.openai.azure.com/
  AZURE_OPENAI_API_KEY     — Azure OpenAI API key
  AZURE_OPENAI_API_VERSION — e.g. 2024-02-01
  AZURE_OPENAI_DEPLOYMENT  — deployment name (e.g. gpt-4o or gpt-4o-mini)
"""

import base64
import json
import logging
import os
import time
from typing import Optional

from openai import AzureOpenAI

from pipeline.pdf_processor import PageData

logger = logging.getLogger(__name__)

# ── Lazy client init ──────────────────────────────────────────────────────────
_client: Optional[AzureOpenAI] = None


def _get_client() -> AzureOpenAI:
    global _client
    if _client is None:
        _client = AzureOpenAI(
            azure_endpoint=os.environ["AZURE_OPENAI_ENDPOINT"],
            api_key=os.environ["AZURE_OPENAI_API_KEY"],
            api_version=os.environ.get("AZURE_OPENAI_API_VERSION", "2024-02-01"),
        )
        logger.debug(
            "Azure OpenAI client initialised | endpoint=%s",
            os.environ["AZURE_OPENAI_ENDPOINT"],
        )
    return _client


# ── Prompt ────────────────────────────────────────────────────────────────────

_SYSTEM_PROMPT = (
    "You are a document analysis expert specialising in product brochures. "
    "You extract structured information from slide-style PDF pages for ingestion "
    "into a product knowledge base (RAG corpus). "
    "Always respond with valid JSON only — no markdown fences, no commentary."
)

_USER_PROMPT_TEMPLATE = """Analyze the attached page from a product brochure PDF.
This is a slide-style document — each page may contain images, diagrams, charts, logos, headlines, callout boxes, and body text.

Return ONLY a JSON object with exactly these fields:

{{
  "page_title": "<The main headline or title visible on this page, or null>",
  "product_name": "<The specific product or product line featured, or null>",
  "page_type": "<One of: cover, table_of_contents, product_overview, feature_detail, technical_specs, pricing, case_study, testimonial, contact, visual_only, other>",
  "summary": "<2-4 sentences describing what this page communicates. Include all key facts, numbers, and claims. Write for a product knowledge base.>",
  "key_points": ["<key point 1>", "<key point 2>"],
  "technical_specs": {{"<spec_name>": "<spec_value>"}},
  "pricing_info": "<Any pricing, package names, or cost information visible, or null>",
  "visual_elements": "<Describe images, diagrams, charts, icons present and what they show>",
  "extracted_text": "<All readable text from the page, cleaned and ordered logically. Include text visible in images. Preserve numbers, model names, and feature names exactly.>",
  "keywords": ["<keyword1>", "<keyword2>"],
  "confidence": "<high|medium|low>"
}}

Machine-extracted text (supplementary — may be incomplete or out of order):
---
{raw_text}
---

Return ONLY valid JSON. No markdown code fences."""


# ── EnrichedPage ──────────────────────────────────────────────────────────────

class EnrichedPage:
    __slots__ = (
        "page_number", "page_title", "product_name", "page_type",
        "summary", "key_points", "technical_specs", "pricing_info",
        "visual_elements", "extracted_text", "keywords", "confidence",
        "enrichment_error",
    )

    def __init__(
        self,
        page_number: int,
        page_title: Optional[str] = None,
        product_name: Optional[str] = None,
        page_type: str = "other",
        summary: str = "",
        key_points: Optional[list] = None,
        technical_specs: Optional[dict] = None,
        pricing_info: Optional[str] = None,
        visual_elements: str = "",
        extracted_text: str = "",
        keywords: Optional[list] = None,
        confidence: str = "low",
        enrichment_error: Optional[str] = None,
    ):
        self.page_number = page_number
        self.page_title = page_title
        self.product_name = product_name
        self.page_type = page_type
        self.summary = summary
        self.key_points = key_points or []
        self.technical_specs = technical_specs or {}
        self.pricing_info = pricing_info
        self.visual_elements = visual_elements
        self.extracted_text = extracted_text
        self.keywords = keywords or []
        self.confidence = confidence
        self.enrichment_error = enrichment_error

    def to_dict(self) -> dict:
        return {slot: getattr(self, slot) for slot in self.__slots__}


# ── Core enrichment functions ─────────────────────────────────────────────────

def enrich_page(
    page: PageData,
    deployment: Optional[str] = None,
    max_retries: int = 3,
    retry_backoff: float = 2.0,
) -> EnrichedPage:
    """
    Send a single page (image + text) to Azure OpenAI and return structured enrichment.

    The page image is sent as a base64 data URL in the vision content block.
    The raw extracted text is embedded in the text prompt as supplementary context.

    Args:
        page:          PageData from pdf_processor.extract_pages()
        deployment:    Azure OpenAI deployment name (default from AZURE_OPENAI_DEPLOYMENT)
        max_retries:   Retry count on transient API errors
        retry_backoff: Exponential backoff base in seconds

    Returns:
        EnrichedPage — always returns, never raises.
        On failure, EnrichedPage.enrichment_error is set and extracted_text
        falls back to the raw PyMuPDF text.
    """
    if not page.image_bytes:
        logger.warning("Page %d has no image — skipping LLM call", page.page_number)
        return EnrichedPage(
            page_number=page.page_number,
            extracted_text=page.raw_text,
            enrichment_error="No page image available for enrichment",
        )

    deployment_name = deployment or os.environ.get("AZURE_OPENAI_DEPLOYMENT", "gpt-4o")
    client = _get_client()

    # Build base64 data URL for the page image
    b64_image = base64.b64encode(page.image_bytes).decode("ascii")
    image_data_url = f"data:image/png;base64,{b64_image}"

    user_prompt = _USER_PROMPT_TEMPLATE.format(raw_text=page.raw_text or "(none)")

    messages = [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {
            "role": "user",
            "content": [
                {
                    "type": "image_url",
                    "image_url": {
                        "url": image_data_url,
                        "detail": "high",   # high detail = full resolution tile analysis
                    },
                },
                {
                    "type": "text",
                    "text": user_prompt,
                },
            ],
        },
    ]

    last_error: Optional[str] = None

    for attempt in range(1, max_retries + 1):
        try:
            t0 = time.time()
            response = client.chat.completions.create(
                model=deployment_name,
                messages=messages,
                temperature=0.1,        # low temp for consistent structured output
                max_tokens=2048,
                response_format={"type": "json_object"},  # enforces JSON output
            )
            elapsed = round(time.time() - t0, 2)

            raw_content = response.choices[0].message.content.strip()
            parsed = json.loads(raw_content)

            logger.info(
                "Azure OpenAI enriched page %d | deployment=%s | attempt=%d | time=%.2fs | tokens=%d",
                page.page_number, deployment_name, attempt, elapsed,
                response.usage.total_tokens if response.usage else 0,
            )
            return _parse_enrichment(page.page_number, parsed)

        except json.JSONDecodeError as e:
            last_error = f"JSON parse error: {e}"
            logger.warning(
                "Page %d attempt %d: JSON parse failed — %s", page.page_number, attempt, e
            )

        except Exception as e:
            last_error = str(e)
            logger.warning(
                "Page %d attempt %d: Azure OpenAI error — %s", page.page_number, attempt, e
            )

        if attempt < max_retries:
            sleep_time = retry_backoff ** attempt
            logger.info("Retrying page %d in %.1fs...", page.page_number, sleep_time)
            time.sleep(sleep_time)

    logger.error(
        "Azure OpenAI enrichment failed for page %d after %d attempts: %s",
        page.page_number, max_retries, last_error,
    )
    return EnrichedPage(
        page_number=page.page_number,
        extracted_text=page.raw_text,
        enrichment_error=f"Enrichment failed after {max_retries} attempts: {last_error}",
    )


def enrich_document(
    pages: list[PageData],
    deployment: Optional[str] = None,
    max_retries: int = 3,
) -> list[EnrichedPage]:
    """
    Enrich all pages sequentially. Never aborts on single-page failure.

    Args:
        pages:       List of PageData from pdf_processor.extract_pages()
        deployment:  Azure OpenAI deployment name (default from AZURE_OPENAI_DEPLOYMENT)
        max_retries: Per-page retry limit

    Returns:
        List of EnrichedPage, same length and order as input.
    """
    results: list[EnrichedPage] = []
    total = len(pages)

    for page in pages:
        logger.info("Enriching page %d/%d...", page.page_number, total)
        enriched = enrich_page(page, deployment=deployment, max_retries=max_retries)
        results.append(enriched)

    successes = sum(1 for r in results if not r.enrichment_error)
    logger.info("Enrichment complete | %d/%d pages successful", successes, total)
    return results


def _parse_enrichment(page_number: int, data: dict) -> EnrichedPage:
    """Map raw Azure OpenAI JSON dict to EnrichedPage with safe defaults."""
    return EnrichedPage(
        page_number=page_number,
        page_title=data.get("page_title"),
        product_name=data.get("product_name"),
        page_type=data.get("page_type", "other"),
        summary=data.get("summary", ""),
        key_points=data.get("key_points") or [],
        technical_specs=data.get("technical_specs") or {},
        pricing_info=data.get("pricing_info"),
        visual_elements=data.get("visual_elements", ""),
        extracted_text=data.get("extracted_text", ""),
        keywords=data.get("keywords") or [],
        confidence=data.get("confidence", "low"),
        enrichment_error=None,
    )
