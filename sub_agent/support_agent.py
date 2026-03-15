"""
Support Agent — PUBLIC, no authentication required.

Provides step-by-step installation guides and product usage guidelines
from the official Movon documentation corpus (separate from sales corpus).
"""

from google.adk.agents import Agent

from utils.llm_model import get_llm_model
from tools.prompt import SUPPORT_AGENT_INSTRUCTION
from tools.support_search import query_installation_guide, query_product_guideline
from tools.multi_intent import get_pending_tasks, resolve_pending_task
from tools.save_memory import save_memory_callback

support_agent = Agent(
    name="support_agent",
    description=(
        "Product Support Specialist — provides installation guides and usage "
        "guidelines from official Movon documentation."
    ),
    model=get_llm_model(),
    instruction=SUPPORT_AGENT_INSTRUCTION,
    tools=[
        query_installation_guide,
        query_product_guideline,
        get_pending_tasks,
        resolve_pending_task,
    ],
    after_agent_callback=save_memory_callback,
)
