"""
Follow-Up Agent — automated cold lead re-engagement.

Triggered when a lead has gone silent after their initial enquiry.
Runs a fixed 4-step workflow (check → get artifact → send → mark) and exits.
Not conversational — invoked by scheduler or root agent on silence detection.
"""

from google.adk.agents import Agent

from utils.llm_model import get_llm_model
from tools.prompt import FOLLOWUP_AGENT_INSTRUCTION
from tools.followup_tools import (
    check_followup_eligibility,
    get_followup_artifact,
    send_followup_message,
    mark_followup_sent,
)
from tools.save_memory import save_memory_callback

followup_agent = Agent(
    name="followup_agent",
    description=(
        "Automated cold-lead re-engagement specialist. "
        "Sends day-based follow-up messages to silent leads who have not yet registered."
    ),
    model=get_llm_model(),
    instruction=FOLLOWUP_AGENT_INSTRUCTION,
    tools=[
        check_followup_eligibility,
        get_followup_artifact,
        send_followup_message,
        mark_followup_sent,
    ],
    after_agent_callback=save_memory_callback,
)
