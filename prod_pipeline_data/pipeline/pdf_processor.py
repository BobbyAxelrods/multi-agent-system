"""
PDF page extractor using PyMuPDF (fitz).

For each page, extracts:
  - Raw text (machine-readable text layer)
  - PNG image (rendered at configurable DPI — captures text-in-images, diagrams, layout)

The image is the primary input to Gemini multimodal.
The text is a supplementary signal passed alongside the image in the prompt.

Works entirely from bytes — no temp files needed (fitz.open(stream=...)).
"""

import base64
import io
import logging
from dataclasses import dataclass, field
from typing import Optional

import fitz  # PyMuPDF

logger = logging.getLogger(__name__)

DEFAULT_DPI = 150  # Good quality for slides; within Gemini image token budget
# 150 DPI on A4/Letter → ~1240×960px — well within limits


class PDFProcessError(Exception):
    pass


@dataclass
class PageData:
    page_number: int               # 1-indexed
    raw_text: str                  # text extracted by PyMuPDF (may be sparse for image-heavy slides)
    image_bytes: bytes             # PNG bytes of the rendered page
    image_base64: str              # base64-encoded PNG for Vertex AI inline_data
    width_pt: float                # page width in points
    height_pt: float               # page height in points
    has_text: bool = False         # True if raw_text is non-empty after stripping
    extraction_error: Optional[str] = None


def extract_pages(pdf_bytes: bytes, dpi: int = DEFAULT_DPI) -> list[PageData]:
    """
    Open a PDF from raw bytes and extract text + rendered image for every page.

    Args:
        pdf_bytes: Raw binary content of the PDF file.
        dpi:       Resolution for page rendering (default 150).
                   Increase to 200 for PDFs with small-font text in images.

    Returns:
        List of PageData, one per page, ordered by page number (1-indexed).

    Raises:
        PDFProcessError: If the PDF cannot be opened (corrupt, encrypted, etc.)
    """
    try:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    except Exception as e:
        raise PDFProcessError(f"Cannot open PDF: {e}") from e

    if doc.is_encrypted:
        doc.close()
        raise PDFProcessError("PDF is encrypted — cannot process without password.")

    total = len(doc)
    logger.info("Opened PDF | pages=%d | dpi=%d", total, dpi)

    pages: list[PageData] = []
    try:
        for i in range(total):
            page_data = _extract_single_page(doc, i, dpi)
            pages.append(page_data)
            logger.debug(
                "Extracted page %d/%d | has_text=%s | image_size=%d bytes",
                page_data.page_number, total, page_data.has_text, len(page_data.image_bytes),
            )
    finally:
        doc.close()

    return pages


def _extract_single_page(doc: fitz.Document, page_index: int, dpi: int) -> PageData:
    """Extract one page — never raises, records errors in PageData.extraction_error."""
    page_number = page_index + 1
    page = doc[page_index]

    # ── Text extraction ───────────────────────────────────────────────────────
    try:
        raw_text = page.get_text("text").strip()
    except Exception as e:
        logger.warning("Text extraction failed on page %d: %s", page_number, e)
        raw_text = ""

    # ── Image rendering ───────────────────────────────────────────────────────
    error: Optional[str] = None
    image_bytes = b""
    image_base64 = ""

    try:
        # matrix scales from 72 DPI (PDF native) to target DPI
        scale = dpi / 72.0
        matrix = fitz.Matrix(scale, scale)
        pixmap = page.get_pixmap(matrix=matrix, alpha=False)

        # Convert to PNG bytes
        image_bytes = pixmap.tobytes("png")
        image_base64 = base64.b64encode(image_bytes).decode("ascii")
    except Exception as e:
        error = f"Image render failed: {e}"
        logger.warning("Image render failed on page %d: %s", page_number, e)

    rect = page.rect
    return PageData(
        page_number=page_number,
        raw_text=raw_text,
        image_bytes=image_bytes,
        image_base64=image_base64,
        width_pt=rect.width,
        height_pt=rect.height,
        has_text=bool(raw_text),
        extraction_error=error,
    )


def page_count(pdf_bytes: bytes) -> int:
    """
    Return the number of pages in a PDF without fully extracting it.
    Use this for pre-flight checks before committing to full extraction.

    Raises:
        PDFProcessError: If the PDF cannot be opened.
    """
    try:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        n = len(doc)
        doc.close()
        return n
    except Exception as e:
        raise PDFProcessError(f"Cannot count pages: {e}") from e
