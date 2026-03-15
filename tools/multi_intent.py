"""
Multi-intent task queue tools.

Allows the root agent to queue multiple user intents and process them
one at a time across sub-agent turns.
"""

from typing import List
from google.adk.tools.tool_context import ToolContext
import logging

logger = logging.getLogger(__name__)


def add_pending_intent(task_description: str, tool_context: ToolContext) -> dict:
    """
    Queue an additional user intent to be handled after the current one.

    Call this for each deferred intent BEFORE delegating to the first sub-agent.

    Args:
        task_description: Short description of the deferred intent.
        tool_context: ADK tool context (injected automatically).

    Returns:
        dict with status and current queue length.
    """
    state = tool_context.state
    queue: List = state.get("pending_tasks", [])
    queue.append(task_description)
    state["pending_tasks"] = queue
    logger.info("Intent queued: '%s' | Queue size: %d", task_description, len(queue))
    return {"status": "queued", "queue_length": len(queue)}


def check_pending_intent(tool_context: ToolContext) -> dict:
    """
    Check the list of pending intents without removing any.

    Call this after a sub-agent finishes to see if more work remains.

    Returns:
        dict with 'pending_tasks' list.
    """
    tasks = tool_context.state.get("pending_tasks", [])
    return {"pending_tasks": tasks, "count": len(tasks)}


# Alias used by sub-agents
get_pending_tasks = check_pending_intent


def resolve_intent(tool_context: ToolContext) -> dict:
    """
    Mark the first pending intent as resolved and remove it from the queue.

    Call this when a sub-agent has finished handling its task.

    Returns:
        dict with the resolved task and remaining queue.
    """
    state = tool_context.state
    queue: List = state.get("pending_tasks", [])
    if not queue:
        return {"resolved": None, "remaining": []}
    resolved = queue.pop(0)
    state["pending_tasks"] = queue
    logger.info("Intent resolved: '%s' | Remaining: %d", resolved, len(queue))
    return {"resolved": resolved, "remaining": queue}


# Alias used by sub-agents
resolve_pending_task = resolve_intent


def clear_pending_tasks(tool_context: ToolContext) -> dict:
    """
    Clear all pending intents. Safety cleanup at the end of a conversation turn.
    """
    tool_context.state["pending_tasks"] = []
    return {"status": "cleared"}
