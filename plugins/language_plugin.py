"""
Language enforcement callback — blocks messages not in English or Bahasa Malaysia.

Used as before_model_callback on the root agent.
Calls the LLM (same Azure deployment) to detect language — no heuristics.
Returns a bilingual refusal and short-circuits if language is unsupported.
Fails open (allows through) on any detection error.
"""

import logging
import os
from typing import Optional

from google.adk.agents.callback_context import CallbackContext
from google.genai.types import Content, Part
from openai import AzureOpenAI

logger = logging.getLogger(__name__)

_REFUSAL = (
    "I can only assist in English or Bahasa Malaysia. "
    "/ Saya hanya boleh membantu dalam Bahasa Inggeris atau Bahasa Malaysia."
)

_SUPPORTED = {"en", "ms"}


def _detect_language(text: str) -> str:
    """Call Azure LLM to get the ISO-639-1 code for the given text. Fails open."""
    try:
        client = AzureOpenAI(
            api_key=os.environ["AZURE_API_KEY"],
            azure_endpoint=os.environ["AZURE_API_BASE"],
            api_version=os.environ.get("AZURE_API_VERSION", "2024-02-01"),
        )
        deployment = os.getenv("LLM_AZURE", "gpt-5-mini").strip('"').lstrip("azure/")
        response = client.chat.completions.create(
            model=deployment,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a language detector. "
                        "Reply with ONLY the ISO-639-1 language code (e.g. en, ms, es, zh, fr). "
                        "No explanation, no punctuation — just the 2-letter code."
                    ),
                },
                {"role": "user", "content": text[:300]},
            ],
            max_completion_tokens=5,
        )
        return response.choices[0].message.content.strip().lower()
    except Exception as e:
        logger.warning("Language detection failed, allowing through: %s", e)
        return "en"


def _extract_last_user_text(llm_request) -> Optional[str]:
    try:
        for content in reversed(getattr(llm_request, "contents", []) or []):
            if getattr(content, "role", None) == "user":
                for part in getattr(content, "parts", []) or []:
                    text = getattr(part, "text", None)
                    if text and text.strip():
                        return text.strip()
    except Exception as e:
        logger.warning("Could not extract user text: %s", e)
    return None


async def enforce_language_callback(
    callback_context: CallbackContext,
    llm_request,
) -> Optional[Content]:
    """
    before_model_callback — attach to any Agent to enforce EN/MS only.
    Returns Content to block, None to allow.
    """
    user_text = _extract_last_user_text(llm_request)
    if not user_text:
        return None

    lang = _detect_language(user_text)

    if lang not in _SUPPORTED:
        logger.info(
            "Language blocked | agent=%s | lang=%s",
            callback_context.agent_name,
            lang,
        )
        return Content(parts=[Part(text=_REFUSAL)])

    logger.debug("Language allowed | agent=%s | lang=%s", callback_context.agent_name, lang)
    return None
