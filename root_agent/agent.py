"""
Root agent — Movon Sales Team Coordinator.

Understands user intent and routes to the right specialist sub-agent.
Handles multi-intent requests by queuing deferred intents before delegating.
"""

from dotenv import load_dotenv

load_dotenv()

from google.adk.agents import Agent
from google.adk.memory import InMemoryMemoryService

from utils.llm_model import get_llm_model
from tools.prompt import SALES_AGENT_INSTRUCTION
# from plugins.language_plugin import enforce_language_callback
from tools.multi_intent import add_pending_intent, get_pending_tasks, clear_pending_tasks
from tools.save_memory import save_memory_callback
from sub_agent.product_info_agent import product_info_agent
from sub_agent.support_agent import support_agent
from sub_agent.purchase_agent import purchase_agent
from sub_agent.followup_agent import followup_agent
from sub_agent.admin_agent import admin_agent

memory_service = InMemoryMemoryService()

root_agent = Agent(
    name="sales_team",
    description="Movon Sales Team Coordinator — routes users to the right specialist.",
    model=get_llm_model(),
    instruction=SALES_AGENT_INSTRUCTION,
    tools=[
        add_pending_intent,
        get_pending_tasks,
        clear_pending_tasks,
    ],
    sub_agents=[
        product_info_agent,
        support_agent,
        purchase_agent,
        followup_agent,
        admin_agent,
    ],
    # before_model_callback=enforce_language_callback,
    after_agent_callback=save_memory_callback,
)
