"""
Product Info Agent — PUBLIC, no authentication required.

Answers customer questions about Movon's products, pricing, features,
integrations, and FAQs using the official product RAG corpus.
"""

from google.adk.agents import Agent

from utils.llm_model import get_llm_model
from tools.prompt import PRODUCT_INFO_AGENT_INSTRUCTION
from tools.product_search import query_product_rag
from tools.multi_intent import get_pending_tasks, resolve_pending_task
from tools.save_memory import save_memory_callback

product_info_agent = Agent(
    name="product_info_agent",
    description=(
        "Product Specialist — answers questions about Movon's features, pricing, "
        "integrations, and plan comparisons using the official product corpus."
    ),
    model=get_llm_model(),
    instruction=PRODUCT_INFO_AGENT_INSTRUCTION,
    tools=[
        query_product_rag,
        get_pending_tasks,
        resolve_pending_task,
    ],
    after_agent_callback=save_memory_callback,
)
