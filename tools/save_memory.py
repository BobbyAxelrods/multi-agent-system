from google.adk.agents.callback_context import CallbackContext


async def save_memory_callback(callback_context: CallbackContext):
    """
    1. callback_context._invocation_context — accesses the current invocation context (the runtime state
    of this agent turn)
    2. .memory_service — the memory backend (could be in-memory, a database, vector store, etc.)
    3. .add_session_to_memory(session) — serializes the current session (messages, context, state) and
    stores it so it can be retrieved later
      Why it matters for your multi-agent sales system:

        - Persistence across turns — without this, each agent turn is stateless; the agent forgets what
        happened before
        - Cross-session recall — stored sessions can be searched/retrieved in future conversations, so the
        agent "remembers" past interactions with a lead/customer
        - Multi-agent coordination — if multiple agents (e.g., a prospecting agent and a closing agent) need
        shared context, they can both read from the same memory store
    """
    await callback_context._invocation_context.memory_service.add_session_to_memory(
        callback_context._invocation_context.session
    )