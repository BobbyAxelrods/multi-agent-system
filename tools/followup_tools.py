"""
Follow-up agent tools.

These tools are used exclusively by the follow_up_agent to:
  1. Check whether a lead needs a follow-up (state + silence check)
  2. Get the right day-based artifact (message + image)
  3. Send the follow-up message via the configured channel
  4. Mark the follow-up as sent so it doesn't repeat

Session state keys consumed / written:
  Read:
    lead_status            : "cold_lead" | "warm_lead" | "hot_lead"
    registration_status    : "Registered" | None
    last_active_at         : ISO datetime string of last user message
    followup_sent_days     : list[int] of day tiers already sent, e.g. [1, 3]
    lead_info              : dict with "name", "phone", "email" etc.

  Written:
    followup_sent_days     : updated after each send
    followup_last_sent_at  : ISO datetime of most recent send
    followup_stop          : True when lead is registered or dormant (>30 days)
"""

import logging
from datetime import datetime, timezone
from typing import Optional

from google.adk.tools.tool_context import ToolContext

from tools.followup_artifacts import get_artifact_for_day, MAX_FOLLOWUP_DAY

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 1. CHECK — should this lead receive a follow-up?
# ---------------------------------------------------------------------------

def check_followup_eligibility(tool_context: ToolContext) -> dict:
    """
    Determine whether the current lead is eligible for a follow-up message.

    Eligibility rules:
      - registration_status must NOT be "Registered"  → if registered, skip
      - lead_status must be "cold_lead"                → only engage cold leads
      - last_active_at must be set                     → we need silence duration
      - days since last_active_at must match a tier    → 1 / 3 / 7 / 14 / 30
      - that tier must not already be in followup_sent_days

    Returns:
        dict with:
            eligible        – bool
            reason          – why eligible or not
            days_silent     – int, days since last user activity
            next_tier_day   – int, the artifact day tier to send (if eligible)
            lead_name       – str, for personalisation
    """
    state = tool_context.state

    # Guard: already registered → stop all follow-ups
    if state.get("registration_status") == "Registered":
        logger.info("Follow-up skipped: lead is Registered")
        state["followup_stop"] = True
        return {
            "eligible": False,
            "reason": "Lead is already registered. No follow-up needed.",
            "days_silent": 0,
            "next_tier_day": None,
            "lead_name": _get_lead_name(state),
        }

    # Guard: not a cold lead
    lead_status = state.get("lead_status", "")
    if lead_status != "cold_lead":
        return {
            "eligible": False,
            "reason": f"Lead status is '{lead_status}', not 'cold_lead'. Follow-up not required.",
            "days_silent": 0,
            "next_tier_day": None,
            "lead_name": _get_lead_name(state),
        }

    # Calculate silence duration
    last_active_raw = state.get("last_active_at")
    if not last_active_raw:
        return {
            "eligible": False,
            "reason": "last_active_at not set in session state. Cannot determine silence duration.",
            "days_silent": 0,
            "next_tier_day": None,
            "lead_name": _get_lead_name(state),
        }

    try:
        last_active = datetime.fromisoformat(last_active_raw)
        if last_active.tzinfo is None:
            last_active = last_active.replace(tzinfo=timezone.utc)
        days_silent = (datetime.now(timezone.utc) - last_active).days
    except ValueError:
        return {
            "eligible": False,
            "reason": f"Cannot parse last_active_at: '{last_active_raw}'. Expected ISO format.",
            "days_silent": 0,
            "next_tier_day": None,
            "lead_name": _get_lead_name(state),
        }

    # Guard: beyond max follow-up window
    if days_silent > MAX_FOLLOWUP_DAY:
        logger.info("Follow-up stopped: lead dormant for %d days (max %d)", days_silent, MAX_FOLLOWUP_DAY)
        state["followup_stop"] = True
        return {
            "eligible": False,
            "reason": f"Lead has been silent for {days_silent} days — beyond the {MAX_FOLLOWUP_DAY}-day follow-up window.",
            "days_silent": days_silent,
            "next_tier_day": None,
            "lead_name": _get_lead_name(state),
        }

    # Find the right artifact tier
    artifact = get_artifact_for_day(days_silent)
    if not artifact:
        return {
            "eligible": False,
            "reason": f"No follow-up tier matches {days_silent} days of silence.",
            "days_silent": days_silent,
            "next_tier_day": None,
            "lead_name": _get_lead_name(state),
        }

    tier_day = artifact["day"]

    # Guard: this tier already sent
    sent_days: list = state.get("followup_sent_days", [])
    if tier_day in sent_days:
        return {
            "eligible": False,
            "reason": f"Day-{tier_day} follow-up already sent.",
            "days_silent": days_silent,
            "next_tier_day": None,
            "lead_name": _get_lead_name(state),
        }

    logger.info(
        "Follow-up eligible: lead='%s' | days_silent=%d | tier=day_%d",
        _get_lead_name(state), days_silent, tier_day,
    )
    return {
        "eligible": True,
        "reason": f"Lead is cold and has been silent for {days_silent} days. Day-{tier_day} follow-up due.",
        "days_silent": days_silent,
        "next_tier_day": tier_day,
        "lead_name": _get_lead_name(state),
    }


# ---------------------------------------------------------------------------
# 2. GET ARTIFACT — fetch the message + image for the day tier
# ---------------------------------------------------------------------------

def get_followup_artifact(day: int, tool_context: ToolContext) -> dict:
    """
    Retrieve the follow-up artifact (message template + image) for a given day tier.

    Args:
        day: The day tier — must be one of 1, 3, 7, 14, 30.
        tool_context: ADK tool context (injected automatically).

    Returns:
        dict with message, image_url, image_caption, cta, tone.
        Personalises {name} with the lead's name from session state.
    """
    from tools.followup_artifacts import FOLLOWUP_ARTIFACTS

    artifact = FOLLOWUP_ARTIFACTS.get(day)
    if not artifact:
        return {
            "success": False,
            "error": f"No artifact found for day {day}. Valid tiers: 1, 3, 7, 14, 30.",
        }

    lead_name = _get_lead_name(tool_context.state)
    personalised_message = artifact["message"].format(name=lead_name)

    return {
        "success":       True,
        "day":           artifact["day"],
        "tone":          artifact["tone"],
        "message":       personalised_message,
        "image_url":     artifact["image_url"],
        "image_caption": artifact["image_caption"],
        "cta":           artifact["cta"],
        "full_text":     f"{personalised_message}\n\n{artifact['cta']}",
    }


# ---------------------------------------------------------------------------
# 3. SEND — dispatch the follow-up via messaging channel
# ---------------------------------------------------------------------------

def send_followup_message(
    day: int,
    channel: str,
    tool_context: ToolContext,
) -> dict:
    """
    Send the day-based follow-up message to the lead.

    Composes the full message (text + image) and dispatches it via the
    specified channel. Currently a stub — replace the send logic with
    your real channel integration (WhatsApp Business API, email, etc.).

    Args:
        day: The day tier artifact to send — one of 1, 3, 7, 14, 30.
        channel: Delivery channel — "whatsapp" | "email" | "sms".
        tool_context: ADK tool context (injected automatically).

    Returns:
        dict with send status, channel, recipient, and artifact used.
    """
    state = tool_context.state

    # Get artifact
    artifact_result = get_followup_artifact(day, tool_context)
    if not artifact_result.get("success"):
        return {"success": False, "error": artifact_result.get("error")}

    # Get recipient contact
    lead_info: dict = state.get("lead_info", {})
    lead_name  = _get_lead_name(state)
    recipient  = _get_recipient(channel, lead_info)

    if not recipient:
        return {
            "success": False,
            "error": (
                f"No {channel} contact found in lead_info. "
                f"Available keys: {list(lead_info.keys())}"
            ),
        }

    # -----------------------------------------------------------------------
    # TODO: Replace this stub with your real channel integration
    #
    # WhatsApp Business API:
    #   POST https://graph.facebook.com/v18.0/{phone_id}/messages
    #   body = { type: "image", image: { link: image_url }, caption: message }
    #
    # Email (SendGrid / SES):
    #   send_email(to=recipient, subject="...", html=render_template(...))
    #
    # SMS (Twilio):
    #   client.messages.create(to=recipient, body=full_text, media_url=image_url)
    # -----------------------------------------------------------------------

    logger.info(
        "[STUB] Sending day-%d follow-up | channel=%s | recipient=%s | lead=%s",
        day, channel, recipient, lead_name,
    )

    return {
        "success":       True,
        "channel":       channel,
        "recipient":     recipient,
        "lead_name":     lead_name,
        "day_tier":      day,
        "message_sent":  artifact_result["full_text"],
        "image_url":     artifact_result["image_url"],
        "status":        "sent",
        "note":          "Stub — replace with real channel integration.",
    }


# ---------------------------------------------------------------------------
# 4. MARK SENT — record the tier so it doesn't fire again
# ---------------------------------------------------------------------------

def mark_followup_sent(day: int, tool_context: ToolContext) -> dict:
    """
    Record that a follow-up for a specific day tier has been sent.

    Updates followup_sent_days and followup_last_sent_at in session state.
    Call this immediately after a successful send_followup_message.

    Args:
        day: The day tier that was just sent — one of 1, 3, 7, 14, 30.
        tool_context: ADK tool context (injected automatically).

    Returns:
        dict with updated sent_days list.
    """
    state = tool_context.state
    sent_days: list = state.get("followup_sent_days", [])

    if day not in sent_days:
        sent_days.append(day)
        sent_days.sort()

    state["followup_sent_days"]    = sent_days
    state["followup_last_sent_at"] = datetime.now(timezone.utc).isoformat()

    logger.info("Follow-up day-%d marked as sent | all sent tiers: %s", day, sent_days)
    return {
        "success":        True,
        "marked_day":     day,
        "followup_sent_days": sent_days,
        "followup_last_sent_at": state["followup_last_sent_at"],
    }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_lead_name(state: dict) -> str:
    """Extract lead name from state, fallback to 'there'."""
    lead_info = state.get("lead_info", {})
    return lead_info.get("name") or state.get("lead_name") or "there"


def _get_recipient(channel: str, lead_info: dict) -> Optional[str]:
    """Map channel to the right contact field in lead_info."""
    mapping = {
        "whatsapp": lead_info.get("phone") or lead_info.get("whatsapp"),
        "email":    lead_info.get("email"),
        "sms":      lead_info.get("phone"),
    }
    return mapping.get(channel.lower())
