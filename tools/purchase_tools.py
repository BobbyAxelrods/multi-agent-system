"""
Purchase journey tools for the purchase_agent.

Handles the full end-to-end purchase onboarding flow:

  Stage 1 — INTENT      : raise ticket, set state, tell user what to prepare
  Stage 2 — PAYMENT     : present QR, verify receipt upload
  Stage 3 — DETAILS     : collect KYC fields (name, IC, tel, email, address)
  Stage 4 — FORM        : generate pre-filled form PDF, request user signature
  Stage 5 — STORE       : upload signed form + receipt to GCS bucket
  Stage 6 — ESCALATE    : hand off ticket to live sales agent

Session state keys written:
  purchase_ticket_id        str   — unique ticket reference
  purchase_status           str   — current stage (see PURCHASE_STAGES)
  purchase_product          str   — product the user wants to buy
  purchase_payment_verified bool  — True once receipt confirmed
  purchase_kyc              dict  — {name, ic_number, phone, email, address}
  purchase_form_gcs_uri     str   — GCS path of generated form PDF
  purchase_signed_gcs_uri   str   — GCS path of signed form
  purchase_receipt_gcs_uri  str   — GCS path of payment receipt
  purchase_escalated        bool  — True once handed to live agent
"""

import logging
import os
import uuid
from datetime import datetime, timezone
from typing import Optional

from google.adk.tools.tool_context import ToolContext

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Purchase stage constants
# ---------------------------------------------------------------------------
PURCHASE_STAGES = {
    "INITIATED":      "initiated",       # ticket raised, user briefed
    "AWAITING_PMT":   "awaiting_payment",# QR shown, waiting for receipt
    "PAYMENT_DONE":   "payment_done",    # receipt verified
    "COLLECTING_KYC": "collecting_kyc",  # gathering user details
    "KYC_DONE":       "kyc_done",        # all details collected
    "FORM_SENT":      "form_sent",       # form generated and sent to user
    "FORM_SIGNED":    "form_signed",     # user confirmed signature
    "STORED":         "stored",          # files uploaded to GCS
    "ESCALATED":      "escalated",       # handed to live agent
}

# QR code image shown to user for RM 1 payment
PAYMENT_QR_URL = os.getenv(
    "PAYMENT_QR_URL",
    "gs://movon-assets/payment/rm1_qr_code.png",
)

# GCS bucket for storing purchase documents
PURCHASE_BUCKET = os.getenv("PURCHASE_BUCKET", "movon-purchase-docs")


# ---------------------------------------------------------------------------
# Stage 1 — Raise ticket and brief the user
# ---------------------------------------------------------------------------

def raise_purchase_ticket(product_desired: str, tool_context: ToolContext) -> dict:
    """
    Raise a purchase ticket and brief the user on what they need to prepare.

    Call this as soon as the user confirms they want to proceed with a purchase.

    Args:
        product_desired: Name / plan the user wants to buy (e.g. "Growth Plan").
        tool_context: ADK tool context (injected automatically).

    Returns:
        dict with ticket_id, status, product, and preparation checklist.
    """
    ticket_id = f"TKT-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"

    tool_context.state["purchase_ticket_id"]   = ticket_id
    tool_context.state["purchase_status"]      = PURCHASE_STAGES["INITIATED"]
    tool_context.state["purchase_product"]     = product_desired
    tool_context.state["purchase_payment_verified"] = False
    tool_context.state["purchase_escalated"]   = False

    logger.info("Purchase ticket raised | ticket=%s | product=%s", ticket_id, product_desired)

    return {
        "success":          True,
        "ticket_id":        ticket_id,
        "status":           PURCHASE_STAGES["INITIATED"],
        "product_desired":  product_desired,
        "preparation_checklist": [
            "1. RM 1 registration payment via QR code (we will show you the QR next)",
            "2. Your full name (as per IC)",
            "3. Your IC number (MyKad / NRIC)",
            "4. Your phone number",
            "5. Your email address",
            "6. Your full address",
        ],
        "message": (
            f"Great news! Your purchase ticket **{ticket_id}** has been created for "
            f"**{product_desired}**.\n\n"
            "Here's what we'll do together:\n"
            "• Step 1 — Make a **RM 1** registration payment via QR code\n"
            "• Step 2 — Share your personal details so we can fill the form for you\n"
            "• Step 3 — Review and sign the form\n"
            "• Step 4 — Our sales team takes over to complete your onboarding\n\n"
            "Ready? Let's start with the payment!"
        ),
    }


# ---------------------------------------------------------------------------
# Stage 2 — Present QR and verify payment receipt
# ---------------------------------------------------------------------------

def get_payment_qr(tool_context: ToolContext) -> dict:
    """
    Return the RM 1 payment QR code details for the user.

    Present this immediately after raising the ticket. The user must make
    a RM 1 payment and share the receipt screenshot/image.

    Returns:
        dict with qr_image_url and payment instructions.
    """
    ticket_id = tool_context.state.get("purchase_ticket_id", "N/A")
    tool_context.state["purchase_status"] = PURCHASE_STAGES["AWAITING_PMT"]

    logger.info("Payment QR requested | ticket=%s", ticket_id)

    return {
        "success":       True,
        "ticket_id":     ticket_id,
        "qr_image_url":  PAYMENT_QR_URL,
        "amount":        "RM 1.00",
        "reference":     ticket_id,
        "instructions":  (
            "Please make a payment of **RM 1.00** using the QR code above.\n"
            f"Use **{ticket_id}** as the payment reference/description.\n\n"
            "Once done, please **share your payment receipt** (screenshot or photo) here."
        ),
        "status": PURCHASE_STAGES["AWAITING_PMT"],
    }


def verify_payment_receipt(receipt_confirmed: bool, tool_context: ToolContext) -> dict:
    """
    Mark the RM 1 payment as verified after the user shares their receipt.

    In production, connect this to your payment gateway webhook or
    manually review the receipt image uploaded by the user.

    Args:
        receipt_confirmed: True if receipt has been reviewed and accepted.
        tool_context: ADK tool context (injected automatically).

    Returns:
        dict with verification status.
    """
    ticket_id = tool_context.state.get("purchase_ticket_id", "N/A")

    if not receipt_confirmed:
        return {
            "success": False,
            "ticket_id": ticket_id,
            "message": "Payment not yet confirmed. Please share your receipt to continue.",
        }

    tool_context.state["purchase_payment_verified"] = True
    tool_context.state["purchase_status"] = PURCHASE_STAGES["PAYMENT_DONE"]
    logger.info("Payment verified | ticket=%s", ticket_id)

    return {
        "success":    True,
        "ticket_id":  ticket_id,
        "status":     PURCHASE_STAGES["PAYMENT_DONE"],
        "message":    "Payment of RM 1.00 confirmed! Now let's collect your details.",
    }


# ---------------------------------------------------------------------------
# Stage 3 — Collect KYC details
# ---------------------------------------------------------------------------

def save_kyc_field(field: str, value: str, tool_context: ToolContext) -> dict:
    """
    Save a single KYC detail field to session state.

    Call this once per field as the user provides their information.
    Do not ask for all fields at once — collect them conversationally.

    Args:
        field: One of: name, ic_number, phone, email, address.
        value: The value provided by the user.
        tool_context: ADK tool context (injected automatically).

    Returns:
        dict with saved field and current KYC completion status.
    """
    VALID_FIELDS = {"name", "ic_number", "phone", "email", "address"}

    if field not in VALID_FIELDS:
        return {
            "success": False,
            "error": f"Invalid field '{field}'. Valid fields: {sorted(VALID_FIELDS)}",
        }

    kyc: dict = tool_context.state.get("purchase_kyc", {})
    kyc[field] = value
    tool_context.state["purchase_kyc"] = kyc
    tool_context.state["purchase_status"] = PURCHASE_STAGES["COLLECTING_KYC"]

    filled   = [f for f in VALID_FIELDS if kyc.get(f)]
    missing  = [f for f in VALID_FIELDS if not kyc.get(f)]

    if not missing:
        tool_context.state["purchase_status"] = PURCHASE_STAGES["KYC_DONE"]

    logger.info("KYC field saved | field=%s | ticket=%s | missing=%s",
                field, tool_context.state.get("purchase_ticket_id"), missing)

    return {
        "success":    True,
        "saved":      {field: value},
        "filled":     filled,
        "missing":    missing,
        "kyc_complete": len(missing) == 0,
        "status":     tool_context.state["purchase_status"],
    }


def get_kyc_status(tool_context: ToolContext) -> dict:
    """
    Return the current KYC completion status — which fields are filled and which are missing.

    Use this to decide what to ask next without re-asking already answered fields.

    Returns:
        dict with kyc dict, filled list, missing list, kyc_complete bool.
    """
    REQUIRED_FIELDS = ["name", "ic_number", "phone", "email", "address"]
    kyc: dict = tool_context.state.get("purchase_kyc", {})
    filled  = [f for f in REQUIRED_FIELDS if kyc.get(f)]
    missing = [f for f in REQUIRED_FIELDS if not kyc.get(f)]

    return {
        "kyc":          kyc,
        "filled":       filled,
        "missing":      missing,
        "kyc_complete": len(missing) == 0,
        "ticket_id":    tool_context.state.get("purchase_ticket_id"),
    }


# ---------------------------------------------------------------------------
# Stage 4 — Generate pre-filled form and request signature
# ---------------------------------------------------------------------------

def generate_purchase_form(tool_context: ToolContext) -> dict:
    """
    Generate a pre-filled purchase/registration form PDF from collected KYC data.

    In production, use a PDF generation library (e.g. ReportLab, WeasyPrint,
    or a Google Docs template merge) and upload the result to GCS.

    Returns:
        dict with form_gcs_uri and signing instructions for the user.
    """
    state     = tool_context.state
    ticket_id = state.get("purchase_ticket_id", "N/A")
    kyc       = state.get("purchase_kyc", {})
    product   = state.get("purchase_product", "Unknown Product")

    missing = [f for f in ["name", "ic_number", "phone", "email", "address"] if not kyc.get(f)]
    if missing:
        return {
            "success": False,
            "error":   f"Cannot generate form — missing KYC fields: {missing}",
            "ticket_id": ticket_id,
        }

    # TODO: Replace stub with real PDF generation + GCS upload
    form_gcs_uri = f"gs://{PURCHASE_BUCKET}/forms/{ticket_id}/purchase_form_prefilled.pdf"
    state["purchase_form_gcs_uri"] = form_gcs_uri
    state["purchase_status"]       = PURCHASE_STAGES["FORM_SENT"]

    logger.info("Purchase form generated (stub) | ticket=%s | uri=%s", ticket_id, form_gcs_uri)

    return {
        "success":       True,
        "ticket_id":     ticket_id,
        "product":       product,
        "form_gcs_uri":  form_gcs_uri,
        "kyc_summary":   kyc,
        "status":        PURCHASE_STAGES["FORM_SENT"],
        "signing_instructions": (
            "Your registration form has been pre-filled with your details.\n\n"
            "Please review the form carefully and reply **'I confirm and sign'** "
            "to give your digital consent and signature.\n\n"
            "By confirming, you agree that all the details above are correct."
        ),
        "message": (
            f"Here's a summary of what we've filled in for you:\n"
            f"• Name      : {kyc.get('name')}\n"
            f"• IC Number : {kyc.get('ic_number')}\n"
            f"• Phone     : {kyc.get('phone')}\n"
            f"• Email     : {kyc.get('email')}\n"
            f"• Address   : {kyc.get('address')}\n"
            f"• Product   : {product}\n\n"
            "Please review and confirm by replying **'I confirm and sign'**."
        ),
    }


def record_user_signature(confirmed: bool, tool_context: ToolContext) -> dict:
    """
    Record the user's digital consent/signature confirmation.

    Args:
        confirmed: True if the user replied with consent ("I confirm and sign").
        tool_context: ADK tool context (injected automatically).

    Returns:
        dict with signature status.
    """
    ticket_id = tool_context.state.get("purchase_ticket_id", "N/A")

    if not confirmed:
        return {
            "success":   False,
            "ticket_id": ticket_id,
            "message":   "Signature not confirmed. Please reply 'I confirm and sign' to proceed.",
        }

    signed_gcs_uri = (
        f"gs://{PURCHASE_BUCKET}/forms/{ticket_id}/purchase_form_signed.pdf"
    )
    tool_context.state["purchase_signed_gcs_uri"] = signed_gcs_uri
    tool_context.state["purchase_status"]          = PURCHASE_STAGES["FORM_SIGNED"]
    tool_context.state["purchase_signed_at"]       = datetime.now(timezone.utc).isoformat()

    logger.info("Signature recorded | ticket=%s", ticket_id)

    return {
        "success":        True,
        "ticket_id":      ticket_id,
        "signed_gcs_uri": signed_gcs_uri,
        "status":         PURCHASE_STAGES["FORM_SIGNED"],
        "message":        "Signature confirmed. Uploading your documents now...",
    }


# ---------------------------------------------------------------------------
# Stage 5 — Store documents in GCS bucket
# ---------------------------------------------------------------------------

def store_purchase_documents(tool_context: ToolContext) -> dict:
    """
    Upload all purchase documents (signed form + payment receipt) to GCS.

    In production, trigger actual GCS uploads here using google-cloud-storage.
    The form PDF is pre-generated; the receipt was uploaded by the user.

    Returns:
        dict with GCS URIs of all stored files.
    """
    state     = tool_context.state
    ticket_id = state.get("purchase_ticket_id", "N/A")

    form_uri   = state.get("purchase_form_gcs_uri")
    signed_uri = state.get("purchase_signed_gcs_uri")

    if not signed_uri:
        return {
            "success":   False,
            "error":     "Form not yet signed. Call record_user_signature first.",
            "ticket_id": ticket_id,
        }

    # TODO: Replace with actual GCS upload calls:
    # from google.cloud import storage
    # client = storage.Client()
    # bucket = client.bucket(PURCHASE_BUCKET)
    # blob = bucket.blob(f"receipts/{ticket_id}/receipt.jpg")
    # blob.upload_from_filename(local_receipt_path)

    receipt_uri = f"gs://{PURCHASE_BUCKET}/receipts/{ticket_id}/payment_receipt.jpg"
    state["purchase_receipt_gcs_uri"] = receipt_uri
    state["purchase_status"]          = PURCHASE_STAGES["STORED"]
    state["purchase_stored_at"]       = datetime.now(timezone.utc).isoformat()

    logger.info("Documents stored (stub) | ticket=%s | signed=%s | receipt=%s",
                ticket_id, signed_uri, receipt_uri)

    return {
        "success":      True,
        "ticket_id":    ticket_id,
        "status":       PURCHASE_STAGES["STORED"],
        "stored_files": {
            "signed_form":      signed_uri,
            "payment_receipt":  receipt_uri,
            "prefilled_form":   form_uri,
        },
        "message": "All documents stored securely. Escalating to our sales team now.",
    }


# ---------------------------------------------------------------------------
# Stage 6 — Escalate to live sales agent
# ---------------------------------------------------------------------------

def escalate_to_live_agent(tool_context: ToolContext) -> dict:
    """
    Escalate the completed purchase ticket to a live sales agent.

    Packages the full ticket context (ticket_id, status, product, KYC,
    document URIs) and raises a handoff notification to the sales team.

    In production, trigger a CRM ticket, Slack alert, or webhook here.

    Returns:
        dict with escalation summary and next steps for the user.
    """
    state     = tool_context.state
    ticket_id = state.get("purchase_ticket_id", "N/A")
    kyc       = state.get("purchase_kyc", {})
    product   = state.get("purchase_product", "Unknown")

    if state.get("purchase_escalated"):
        return {
            "success":   True,
            "ticket_id": ticket_id,
            "message":   f"Ticket {ticket_id} has already been escalated to our sales team.",
        }

    if not state.get("purchase_signed_gcs_uri"):
        return {
            "success":   False,
            "error":     "Documents not yet signed and stored. Complete all steps first.",
            "ticket_id": ticket_id,
        }

    # Build escalation payload
    escalation_payload = {
        "ticket_id":     ticket_id,
        "status":        PURCHASE_STAGES["ESCALATED"],
        "product":       product,
        "customer_kyc":  kyc,
        "documents": {
            "signed_form":     state.get("purchase_signed_gcs_uri"),
            "payment_receipt": state.get("purchase_receipt_gcs_uri"),
            "prefilled_form":  state.get("purchase_form_gcs_uri"),
        },
        "payment_verified": state.get("purchase_payment_verified"),
        "signed_at":        state.get("purchase_signed_at"),
        "escalated_at":     datetime.now(timezone.utc).isoformat(),
    }

    # TODO: Replace with real CRM/notification integration:
    # POST to CRM, send Slack webhook, trigger email to sales team, etc.
    # Example: requests.post(CRM_WEBHOOK_URL, json=escalation_payload)

    state["purchase_status"]    = PURCHASE_STAGES["ESCALATED"]
    state["purchase_escalated"] = True
    state["escalation_payload"] = escalation_payload
    state["registration_status"] = "Registered"  # prevent further follow-ups

    logger.info(
        "[STUB] Escalation raised | ticket=%s | product=%s | customer=%s",
        ticket_id, product, kyc.get("name"),
    )

    return {
        "success":     True,
        "ticket_id":   ticket_id,
        "status":      PURCHASE_STAGES["ESCALATED"],
        "escalation":  escalation_payload,
        "message": (
            f"You're all set, {kyc.get('name', 'there')}! 🎉\n\n"
            f"Your purchase ticket **{ticket_id}** has been handed to our sales team.\n\n"
            "What happens next:\n"
            "• A Movon sales representative will contact you within **1 business day**\n"
            "• They will review your signed form and confirm your onboarding\n"
            "• You'll receive a confirmation email once your account is activated\n\n"
            "Thank you for choosing Movon! If you have any questions in the meantime, "
            "just send us a message here."
        ),
    }


# ---------------------------------------------------------------------------
# Utility — get full ticket summary
# ---------------------------------------------------------------------------

def get_purchase_ticket_status(tool_context: ToolContext) -> dict:
    """
    Return the full current state of the purchase ticket.

    Use this to resume an interrupted purchase flow or to check progress.

    Returns:
        dict with ticket_id, status, product, kyc_complete, docs, escalated.
    """
    state     = tool_context.state
    ticket_id = state.get("purchase_ticket_id")

    if not ticket_id:
        return {
            "has_ticket": False,
            "message":    "No active purchase ticket found. Start by expressing purchase intent.",
        }

    kyc      = state.get("purchase_kyc", {})
    required = ["name", "ic_number", "phone", "email", "address"]
    missing  = [f for f in required if not kyc.get(f)]

    return {
        "has_ticket":          True,
        "ticket_id":           ticket_id,
        "status":              state.get("purchase_status"),
        "product":             state.get("purchase_product"),
        "payment_verified":    state.get("purchase_payment_verified", False),
        "kyc":                 kyc,
        "kyc_complete":        len(missing) == 0,
        "kyc_missing":         missing,
        "form_generated":      bool(state.get("purchase_form_gcs_uri")),
        "form_signed":         bool(state.get("purchase_signed_gcs_uri")),
        "documents_stored":    bool(state.get("purchase_receipt_gcs_uri")),
        "escalated":           state.get("purchase_escalated", False),
        "registration_status": state.get("registration_status"),
    }
