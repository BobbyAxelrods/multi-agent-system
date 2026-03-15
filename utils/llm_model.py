"""
Centralized LLM model factory.

All agents call get_llm_model() — no model init logic is repeated in agent files.
Reads AZURE_API_KEY, AZURE_API_BASE, AZURE_API_VERSION from environment (set in .env).
"""

import os
from functools import lru_cache

from google.adk.models.lite_llm import LiteLlm


@lru_cache(maxsize=1)
def get_llm_model() -> LiteLlm:
    """Return the shared LiteLLM Azure OpenAI model instance."""
    deployment = os.getenv("LLM_AZURE", "gpt-5-mini").strip('"').lstrip("azure/")
    return LiteLlm(f"azure/{deployment}")
