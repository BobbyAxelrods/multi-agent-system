"""
Azure Function App — Telegram PDF Enrichment Pipeline

Two functions:

  [1] telegram_webhook  (HTTP trigger)
      - Receives Telegram webhook POST
      - Validates the secret token
      - Filters for PDF documents only
      - Enqueues a job to Azure Storage Queue
      - Sends immediate "processing..." reply to user
      - Returns 200 OK within < 2 seconds

  [2] pdf_enrichment_worker  (Queue trigger)
      - Picks up a job from the queue
      - Downloads the PDF from Telegram CDN
      - Extracts pages via PyMuPDF (text + PNG render)
      - Enriches each page via Gemini multimodal (structured JSON)
      - Writes enriched text PDF via ReportLab
      - Uploads to Google Cloud Storage
      - Notifies the user via Telegram sendMessage
      - On failure: notifies user, re-raises for queue retry (up to maxDequeueCount=3)

Flow:
  Telegram user sends PDF
    → Telegram POST to /api/telegram_webhook
    → Job enqueued to "pdf-enrichment-jobs" Azure Storage Queue
    → User receives "Processing..." message
    → pdf_enrichment_worker picks up job (no HTTP timeout)
    → Enrichment pipeline runs (minutes)
    → User receives GCS URI on success, or error message on failure
"""

import json
import logging
import os
import tempfile
from datetime import datetime, timezone

import azure.functions as func

from pipeline.telegram_client import (
    TelegramError,
    download_file,
    get_file_path,
    send_message,
)
from pipeline.pdf_processor import extract_pages, PDFProcessError
from pipeline.gemini_enricher import enrich_document
from pipeline.pdf_writer import write_enriched_pdf
from pipeline.gcs_uploader import upload_to_gcs

# ── Logging ───────────────────────────────────────────────────────────────────
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ── Config from environment ───────────────────────────────────────────────────
BOT_TOKEN       = os.environ["TELEGRAM_BOT_TOKEN"]
WEBHOOK_SECRET  = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "")
GCS_BUCKET      = os.environ["GCS_ENRICHMENT_OUTPUT_BUCKET"]
GCS_PREFIX      = os.environ.get("GCS_OUTPUT_PREFIX", "enriched")
PDF_MAX_BYTES   = int(os.environ.get("PDF_MAX_SIZE_BYTES", str(20 * 1024 * 1024)))  # 20 MB
PDF_MAX_PAGES   = int(os.environ.get("PDF_MAX_PAGES", "50"))
PDF_DPI         = int(os.environ.get("PDF_PAGE_DPI", "150"))

# ── Azure Function App ────────────────────────────────────────────────────────
app = func.FunctionApp(http_auth_level=func.AuthLevel.ANONYMOUS)


# =============================================================================
# Function 1 — Telegram Webhook Receiver
# =============================================================================

@app.route(route="telegram_webhook", methods=["POST"])
@app.queue_output(
    arg_name="outqueue",
    queue_name="pdf-enrichment-jobs",
    connection="AZURE_STORAGE_CONNECTION_STRING",
)
def telegram_webhook(
    req: func.HttpRequest,
    outqueue: func.Out[str],
) -> func.HttpResponse:
    """
    Receives and validates Telegram webhook updates.
    Enqueues PDF jobs; returns 200 immediately for all valid requests.

    IMPORTANT: Always returns HTTP 200 — non-200 causes Telegram to retry.
    """

    # ── 1. Validate secret token ──────────────────────────────────────────────
    incoming_secret = req.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if WEBHOOK_SECRET and incoming_secret != WEBHOOK_SECRET:
        logger.warning("Invalid webhook secret token — ignoring")
        # Return 200 to prevent Telegram retry storm
        return func.HttpResponse("OK", status_code=200)

    # ── 2. Parse JSON body ────────────────────────────────────────────────────
    try:
        update = req.get_json()
    except Exception:
        logger.exception("Failed to parse Telegram update JSON")
        return func.HttpResponse("OK", status_code=200)

    update_id = update.get("update_id")
    message   = update.get("message", {})
    chat      = message.get("chat", {})
    chat_id   = chat.get("id")
    document  = message.get("document")
    from_user = message.get("from", {})

    logger.info(
        "Webhook received | update_id=%s | chat_id=%s | user=%s",
        update_id, chat_id, from_user.get("username", "unknown"),
    )

    # ── 3. Only handle PDF documents ──────────────────────────────────────────
    if not document:
        # Non-document message (text, photo, etc.) — silently ignore
        if chat_id and message.get("text"):
            try:
                send_message(
                    BOT_TOKEN, chat_id,
                    "Hi! Send me a PDF product brochure and I'll enrich it for the RAG corpus."
                )
            except TelegramError:
                pass
        return func.HttpResponse("OK", status_code=200)

    mime_type = document.get("mime_type", "")
    if mime_type != "application/pdf":
        if chat_id:
            try:
                send_message(BOT_TOKEN, chat_id, "Please send a PDF file. Other file types are not supported.")
            except TelegramError:
                pass
        return func.HttpResponse("OK", status_code=200)

    # ── 4. Extract document metadata ──────────────────────────────────────────
    file_id   = document.get("file_id")
    file_name = document.get("file_name", "document.pdf")
    file_size = document.get("file_size", 0)

    if not file_id or not chat_id:
        logger.error("Missing file_id or chat_id in document message")
        return func.HttpResponse("OK", status_code=200)

    # ── 5. File size check ────────────────────────────────────────────────────
    if file_size > PDF_MAX_BYTES:
        mb = round(file_size / (1024 * 1024), 1)
        try:
            send_message(
                BOT_TOKEN, chat_id,
                f"Sorry, your file is {mb} MB. Maximum supported size is 20 MB.\n"
                "Please compress the PDF or split it into smaller files."
            )
        except TelegramError:
            pass
        return func.HttpResponse("OK", status_code=200)

    # ── 6. Enqueue job ────────────────────────────────────────────────────────
    job = {
        "chat_id":     chat_id,
        "file_id":     file_id,
        "file_name":   file_name,
        "file_size":   file_size,
        "update_id":   update_id,
        "username":    from_user.get("username"),
        "enqueued_at": datetime.now(timezone.utc).isoformat(),
    }
    outqueue.set(json.dumps(job))

    logger.info(
        "Job enqueued | chat_id=%s | file=%s | size=%d bytes",
        chat_id, file_name, file_size,
    )

    # ── 7. Acknowledge user immediately ───────────────────────────────────────
    try:
        send_message(
            BOT_TOKEN, chat_id,
            f"Received '{file_name}' ({round(file_size/1024, 1)} KB).\n\n"
            "Enriching your document now...\n"
            "I'll send you the GCS link when it's ready. This may take a few minutes."
        )
    except TelegramError as e:
        logger.warning("Could not send acknowledgement: %s", e)

    return func.HttpResponse("OK", status_code=200)


# =============================================================================
# Function 2 — PDF Enrichment Worker
# =============================================================================

@app.queue_trigger(
    arg_name="msg",
    queue_name="pdf-enrichment-jobs",
    connection="AZURE_STORAGE_CONNECTION_STRING",
)
def pdf_enrichment_worker(msg: func.QueueMessage) -> None:
    """
    Processes a PDF enrichment job from the queue.

    Steps:
      1. Deserialise queue message
      2. Download PDF from Telegram CDN (two-step: getFile → download)
      3. Pre-flight: page count check
      4. Extract pages: PyMuPDF text + PNG render
      5. Enrich pages: Gemini multimodal → structured JSON
      6. Write enriched PDF: ReportLab → /tmp
      7. Upload to GCS
      8. Notify user via Telegram

    On any unhandled exception:
      - User is notified of the failure
      - Exception is re-raised → Azure retries up to maxDequeueCount=3
      - After 3 failures → message moves to pdf-enrichment-jobs-poison queue
    """
    # ── 1. Deserialise job ────────────────────────────────────────────────────
    raw = msg.get_body().decode("utf-8")
    job = json.loads(raw)

    chat_id   = job["chat_id"]
    file_id   = job["file_id"]
    file_name = job["file_name"]
    dequeue_count = msg.dequeue_count or 1

    logger.info(
        "Worker started | chat_id=%s | file=%s | dequeue_count=%d",
        chat_id, file_name, dequeue_count,
    )

    # Notify user on retry attempts
    if dequeue_count > 1:
        try:
            send_message(
                BOT_TOKEN, chat_id,
                f"Retrying enrichment of '{file_name}' (attempt {dequeue_count})..."
            )
        except TelegramError:
            pass

    try:
        # ── 2. Download PDF from Telegram ─────────────────────────────────────
        logger.info("Downloading PDF from Telegram | file_id=%s", file_id)
        file_path = get_file_path(BOT_TOKEN, file_id)
        pdf_bytes = download_file(BOT_TOKEN, file_path)
        logger.info("Downloaded %d bytes", len(pdf_bytes))

        # ── 3. Pre-flight: page count check ───────────────────────────────────
        from pipeline.pdf_processor import page_count
        n_pages = page_count(pdf_bytes)
        logger.info("PDF page count: %d", n_pages)

        if n_pages > PDF_MAX_PAGES:
            send_message(
                BOT_TOKEN, chat_id,
                f"Sorry, your PDF has {n_pages} pages. Maximum supported is {PDF_MAX_PAGES} pages.\n"
                "Please split the document into smaller parts."
            )
            return  # clean exit — do NOT re-raise (no retry needed)

        # ── 4. Extract pages ──────────────────────────────────────────────────
        logger.info("Extracting pages | dpi=%d", PDF_DPI)
        pages = extract_pages(pdf_bytes, dpi=PDF_DPI)

        # ── 5. Enrich pages via Gemini ────────────────────────────────────────
        logger.info("Starting Gemini enrichment for %d pages", len(pages))
        enrichments = enrich_document(pages)

        # ── 6. Write enriched PDF ─────────────────────────────────────────────
        timestamp   = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        stem        = file_name.rsplit(".", 1)[0]
        out_name    = f"{stem}_{timestamp}_enriched.pdf"
        output_path = os.path.join(tempfile.gettempdir(), out_name)

        logger.info("Writing enriched PDF → %s", output_path)
        write_enriched_pdf(pages, enrichments, output_path, file_name)

        # ── 7. Upload to GCS ──────────────────────────────────────────────────
        destination = f"{GCS_PREFIX}/{chat_id}/{out_name}"
        logger.info("Uploading to GCS | bucket=%s | blob=%s", GCS_BUCKET, destination)
        gcs_uri = upload_to_gcs(output_path, GCS_BUCKET, destination)

        # ── 8. Cleanup /tmp ───────────────────────────────────────────────────
        try:
            os.remove(output_path)
        except OSError:
            pass

        # ── 9. Notify user ────────────────────────────────────────────────────
        successful_pages = sum(1 for e in enrichments if not e.enrichment_error)
        failed_pages     = len(enrichments) - successful_pages

        summary_lines = [
            f"Your PDF '{file_name}' has been enriched successfully!",
            f"",
            f"Pages processed:  {len(pages)}",
            f"Pages enriched:   {successful_pages}",
        ]
        if failed_pages:
            summary_lines.append(f"Pages with errors: {failed_pages} (raw text preserved)")

        summary_lines += [
            f"",
            f"Stored at:",
            f"{gcs_uri}",
            f"",
            f"You can now import this URI into your Vertex AI RAG corpus.",
        ]

        send_message(BOT_TOKEN, chat_id, "\n".join(summary_lines))

        logger.info(
            "Worker completed | chat_id=%s | file=%s | pages=%d | gcs=%s",
            chat_id, file_name, len(pages), gcs_uri,
        )

    except PDFProcessError as e:
        # Unrecoverable PDF error — notify and do NOT retry
        logger.error("PDF processing error | file=%s | error=%s", file_name, e)
        try:
            send_message(
                BOT_TOKEN, chat_id,
                f"Could not process '{file_name}'.\n\n"
                f"Reason: {e}\n\n"
                "Please check the file is a valid, unencrypted PDF and try again."
            )
        except TelegramError:
            pass
        # Do NOT re-raise — no point retrying a corrupt PDF

    except Exception as e:
        # Transient error — notify user and re-raise for queue retry
        logger.exception(
            "Enrichment failed | chat_id=%s | file=%s | dequeue=%d",
            chat_id, file_name, dequeue_count,
        )
        try:
            if dequeue_count >= 3:
                send_message(
                    BOT_TOKEN, chat_id,
                    f"Sorry, enrichment of '{file_name}' failed after 3 attempts.\n"
                    "Please try again later or contact support."
                )
            else:
                send_message(
                    BOT_TOKEN, chat_id,
                    f"Encountered an error processing '{file_name}'. Retrying automatically..."
                )
        except TelegramError:
            pass
        raise  # re-raise → Azure Queue retry
