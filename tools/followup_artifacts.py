"""
Follow-up artifact library — day-based engagement content for cold leads.

Each artifact contains:
  - day          : trigger day (days since last user activity)
  - message      : personalised text template (use {name} placeholder)
  - image_url    : GCS or CDN URL for the accompanying image/infographic
  - cta          : call-to-action appended after the message
  - tone         : descriptor for the LLM to match the right energy

Rules:
  - Only fire for leads where lead_status == "cold_lead"
  - SKIP entirely if registration_status == "Registered"
  - Each day tier fires ONCE (tracked via followup_sent_days in session state)
  - After Day 30, stop follow-up (lead is considered dormant)
"""

from typing import Optional

# ---------------------------------------------------------------------------
# Artifact library — ordered by day
# ---------------------------------------------------------------------------
FOLLOWUP_ARTIFACTS = {
    1: {
        "day": 1,
        "tone": "warm and curious",
        "message": (
            "Hi {name}! 👋 Just checking in — you reached out earlier and we'd love "
            "to help you find the right solution. Still exploring your options?"
        ),
        "image_url": "gs://movon-assets/followup/day1_product_overview.png",
        "image_caption": "Quick overview of what Movon can do for you",
        "cta": "Reply here or tap below — happy to answer any questions!",
    },
    3: {
        "day": 3,
        "tone": "value-driven, social proof",
        "message": (
            "Hi {name}! 🚀 Thought this might be useful — here's how businesses "
            "like yours are using Movon to grow faster. You're in good company!"
        ),
        "image_url": "gs://movon-assets/followup/day3_case_study.png",
        "image_caption": "Real results from real customers",
        "cta": "Curious how this could work for you? Let's chat — no pressure.",
    },
    7: {
        "day": 7,
        "tone": "educational, feature highlight",
        "message": (
            "Hi {name}! 💡 One week in and we're still here for you. "
            "Did you know Movon's top feature is something most teams didn't expect to love? "
            "Here's a quick look."
        ),
        "image_url": "gs://movon-assets/followup/day7_feature_highlight.png",
        "image_caption": "The feature our customers can't live without",
        "cta": "Want a personalised walkthrough? Just say the word.",
    },
    14: {
        "day": 14,
        "tone": "urgency, soft offer",
        "message": (
            "Hi {name}! ⏳ We've been holding a spot for you. "
            "We're running a limited demo session this week — "
            "it's a great chance to see Movon in action with zero commitment."
        ),
        "image_url": "gs://movon-assets/followup/day14_demo_invite.png",
        "image_caption": "Book your free demo — limited slots this week",
        "cta": "Grab a slot now — takes less than 2 minutes to book.",
    },
    30: {
        "day": 30,
        "tone": "low-pressure, keep door open",
        "message": (
            "Hi {name}! 😊 It's been a little while — hope everything's going well. "
            "Whenever you're ready to revisit, we'll be right here. "
            "No rush at all."
        ),
        "image_url": "gs://movon-assets/followup/day30_checkin.png",
        "image_caption": "We're here whenever you're ready",
        "cta": "Drop us a message anytime — we'd love to hear from you.",
    },
}

# Days in order — used to find the right tier
FOLLOWUP_DAY_TIERS = sorted(FOLLOWUP_ARTIFACTS.keys())  # [1, 3, 7, 14, 30]
MAX_FOLLOWUP_DAY = max(FOLLOWUP_DAY_TIERS)               # 30


def get_artifact_for_day(days_since_last_seen: int) -> Optional[dict]:
    """
    Return the artifact for the appropriate day tier, or None if:
      - days_since_last_seen is 0 (user is active)
      - days_since_last_seen exceeds MAX_FOLLOWUP_DAY (lead is dormant)
      - No tier matches the given day count

    Matching logic: find the highest tier that is <= days_since_last_seen
    and has not been sent yet (caller checks followup_sent_days).

    Args:
        days_since_last_seen: Integer number of days since the user last replied.

    Returns:
        artifact dict or None.
    """
    if days_since_last_seen <= 0 or days_since_last_seen > MAX_FOLLOWUP_DAY:
        return None

    matched_day = None
    for tier_day in FOLLOWUP_DAY_TIERS:
        if days_since_last_seen >= tier_day:
            matched_day = tier_day

    return FOLLOWUP_ARTIFACTS.get(matched_day)
