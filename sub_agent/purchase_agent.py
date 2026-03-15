"""
Purchase Agent — end-to-end purchase onboarding for interested leads.

Guides the user through 6 stages:
  1. Raise ticket        — create ticket_id, brief user on what to prepare
  2. Payment             — present RM 1 QR code, verify receipt
  3. KYC collection      — gather name, IC, phone, email, address (one at a time)
  4. Form generation     — pre-fill form, request digital signature
  5. Store documents     — upload signed form + receipt to GCS bucket
  6. Escalate            — hand off to live sales agent, set registration_status=Registered
"""

from google.adk.agents import Agent

from utils.llm_model import get_llm_model
from tools.prompt import PURCHASE_AGENT_INSTRUCTION
from tools.purchase_tools import (
    raise_purchase_ticket,
    get_payment_qr,
    verify_payment_receipt,
    save_kyc_field,
    get_kyc_status,
    generate_purchase_form,
    record_user_signature,
    store_purchase_documents,
    escalate_to_live_agent,
    get_purchase_ticket_status,
)
from tools.save_memory import save_memory_callback

purchase_agent = Agent(
    name="purchase_agent",
    description=(
        "Purchase Onboarding Specialist — guides interested leads through the full "
        "purchase journey: RM 1 payment, KYC collection, form signing, document storage, "
        "and escalation to a live sales agent."
    ),
    model=get_llm_model(),
    instruction=PURCHASE_AGENT_INSTRUCTION,
    tools=[
        raise_purchase_ticket,
        get_payment_qr,
        verify_payment_receipt,
        get_kyc_status,
        save_kyc_field,
        generate_purchase_form,
        record_user_signature,
        store_purchase_documents,
        escalate_to_live_agent,
        get_purchase_ticket_status,
    ],
    after_agent_callback=save_memory_callback,
)
