"""
Admin Agent — PRIVATE, requires authentication.

Manages the product RAG corpus on behalf of authorised Movon admins.
Authentication enforced by the plugin layer — not accessible to public users.
"""

from google.adk.agents import Agent

from utils.llm_model import get_llm_model
from tools.prompt import ADMIN_AGENT_INSTRUCTION
from tools.admin_corpus import (
    get_corpus_stats,
    list_corpus_files,
    import_file_to_corpus,
    delete_corpus_file,
)

from tools.save_memory import save_memory_callback

admin_agent = Agent(
    name="admin_agent",
    description=(
        "Admin-only corpus manager — inspect, import, and delete Movon product "
        "documents in the RAG corpus. Requires authentication."
    ),
    model=get_llm_model(),
    instruction=ADMIN_AGENT_INSTRUCTION,
    tools=[
        get_corpus_stats,
        list_corpus_files,
        import_file_to_corpus,
        delete_corpus_file,
    ],
    after_agent_callback=save_memory_callback,
)
