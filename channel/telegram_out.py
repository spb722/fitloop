from __future__ import annotations

import logging

import httpx

import settings
from schemas import State

logger = logging.getLogger(__name__)

_SEND_URL = f"https://api.telegram.org/bot{settings.TELEGRAM_BOT_TOKEN}/sendMessage"

# #21 — Telegram hard limit per message
MAX_TG_MSG = 4096


def _split_for_telegram(text: str) -> list[str]:
    """Split text into chunks that fit within Telegram's 4096-char limit."""
    if len(text) <= MAX_TG_MSG:
        return [text]
    chunks = []
    while text:
        if len(text) <= MAX_TG_MSG:
            chunks.append(text)
            break
        # Prefer splitting at the last newline before the limit
        cut = text.rfind("\n", 0, MAX_TG_MSG)
        if cut <= 0:
            cut = MAX_TG_MSG  # hard cut if no newline found
        chunks.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    return chunks


def send_reply(chat_id: str, text: str) -> None:
    # #21 — split long replies before sending
    chunks = _split_for_telegram(text)
    if len(chunks) > 1:
        logger.warning(
            "Long reply (%d chars) split into %d Telegram messages for chat_id=%s",
            len(text),
            len(chunks),
            chat_id,
        )
    for chunk in chunks:
        # #19 — timeout, raise_for_status, concise logging
        try:
            resp = httpx.post(
                _SEND_URL,
                json={"chat_id": chat_id, "text": chunk},
                timeout=10.0,
            )
            resp.raise_for_status()
            logger.debug("Telegram send ok chat_id=%s chunk_len=%d", chat_id, len(chunk))
        except httpx.HTTPStatusError as e:
            logger.error(
                "Telegram HTTP error %s chat_id=%s: %s",
                e.response.status_code,
                chat_id,
                e.response.text[:200],
            )
        except httpx.RequestError as e:
            logger.error("Telegram request error chat_id=%s: %s", chat_id, type(e).__name__)


def reply_formatter_node(state: State) -> dict:
    # M0: pass-through. M1: Markdown formatting, truncation, etc.
    return {}
