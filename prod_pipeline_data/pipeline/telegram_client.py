"""
Telegram Bot API client.

Handles:
  - Two-step file download (getFile → download binary)
  - sendMessage to notify users
  - sendDocument to send files back (optional future use)

All functions are synchronous (requests library) — suitable for Azure Functions
which run synchronous Python workers by default.
"""

import logging
from typing import Optional

import requests

logger = logging.getLogger(__name__)

_BASE_URL = "https://api.telegram.org/bot{token}"
_FILE_URL = "https://api.telegram.org/file/bot{token}/{file_path}"

_TIMEOUT = 30  # seconds for all Telegram API calls
_DOWNLOAD_TIMEOUT = 120  # longer timeout for binary file downloads


class TelegramError(Exception):
    pass


def _api_url(token: str) -> str:
    return _BASE_URL.format(token=token)


def get_file_path(bot_token: str, file_id: str) -> str:
    """
    Calls the Telegram getFile API to resolve a file_id into a downloadable file_path.

    Args:
        bot_token: Full Telegram bot token.
        file_id:   The file_id from the incoming document message.

    Returns:
        file_path string (e.g. "documents/file_42.pdf") for use in download_file().

    Raises:
        TelegramError: If the API returns an error or the request fails.
    """
    url = f"{_api_url(bot_token)}/getFile"
    try:
        resp = requests.get(url, params={"file_id": file_id}, timeout=_TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
    except requests.RequestException as e:
        raise TelegramError(f"getFile request failed: {e}") from e

    if not data.get("ok"):
        raise TelegramError(f"getFile returned error: {data.get('description', 'unknown')}")

    file_path = data["result"].get("file_path")
    if not file_path:
        raise TelegramError("getFile response missing file_path")

    logger.debug("Resolved file_id=%s → file_path=%s", file_id, file_path)
    return file_path


def download_file(bot_token: str, file_path: str) -> bytes:
    """
    Downloads a file from the Telegram CDN.

    Args:
        bot_token: Full Telegram bot token.
        file_path: The file_path returned by get_file_path().

    Returns:
        Raw binary content of the file.

    Raises:
        TelegramError: If the download fails.
    """
    url = _FILE_URL.format(token=bot_token, file_path=file_path)
    try:
        resp = requests.get(url, timeout=_DOWNLOAD_TIMEOUT, stream=True)
        resp.raise_for_status()
        content = resp.content
    except requests.RequestException as e:
        raise TelegramError(f"File download failed: {e}") from e

    logger.info("Downloaded %d bytes from Telegram | file_path=%s", len(content), file_path)
    return content


def send_message(
    bot_token: str,
    chat_id: int,
    text: str,
    parse_mode: Optional[str] = None,
    disable_notification: bool = False,
) -> dict:
    """
    Sends a text message to a Telegram chat.

    Args:
        bot_token:            Full Telegram bot token.
        chat_id:              Target chat ID (from the incoming message).
        text:                 Message text (max 4096 chars).
        parse_mode:           Optional: "HTML" or "Markdown" for formatted messages.
        disable_notification: If True, sends silently.

    Returns:
        The Telegram API response dict (the sent Message object).

    Raises:
        TelegramError: If the API returns an error.
    """
    url = f"{_api_url(bot_token)}/sendMessage"
    payload: dict = {
        "chat_id": chat_id,
        "text": text[:4096],  # Telegram hard limit
        "disable_notification": disable_notification,
    }
    if parse_mode:
        payload["parse_mode"] = parse_mode

    try:
        resp = requests.post(url, json=payload, timeout=_TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
    except requests.RequestException as e:
        raise TelegramError(f"sendMessage request failed: {e}") from e

    if not data.get("ok"):
        raise TelegramError(f"sendMessage returned error: {data.get('description', 'unknown')}")

    logger.debug("sendMessage ok | chat_id=%s | text_len=%d", chat_id, len(text))
    return data["result"]
