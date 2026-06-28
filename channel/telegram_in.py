from __future__ import annotations

import asyncio
import base64
import logging
import random
import string
import time
import traceback
from collections import deque

from telegram import Update
from telegram.ext import Application, MessageHandler, filters, ContextTypes

import settings
from graph import graph
from utils.logger import log_flow

logger = logging.getLogger(__name__)

# #20 — in-memory deduplication of update_ids (last 1000).
# TODO: Use DB-backed dedup for restart-resilience in production.
_seen_update_ids: deque = deque(maxlen=1000)


def _make_run_id() -> str:
    return "".join(random.choices(string.ascii_lowercase + string.digits, k=6))


async def _typing_loop(bot, chat_id: str) -> None:
    """Re-send 'typing' action every 4 s — Telegram clears it after ~5 s."""
    try:
        while True:
            await bot.send_chat_action(chat_id=int(chat_id), action="typing")
            await asyncio.sleep(4)
    except asyncio.CancelledError:
        pass


async def _handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    # #20 — deduplicate re-delivered updates
    _uid = update.update_id
    if _uid in _seen_update_ids:
        logger.info("Duplicate update_id=%s skipped", _uid)
        return
    _seen_update_ids.append(_uid)

    message = update.message
    if not message:
        return

    chat_id = str(message.chat_id)
    run_id = _make_run_id()
    t0 = time.monotonic()

    # Short preview for the log — no full message content stored
    if message.text:
        msg_type = "text"
        preview = (message.text[:55] + "…") if len(message.text) > 55 else message.text
    elif message.voice:
        msg_type = "voice"
        preview = "(audio message)"
    elif message.photo:
        caption = message.caption or ""
        msg_type = "photo"
        preview = f"(photo) {caption[:40]}" if caption else "(photo, no caption)"
    else:
        msg_type = "other"
        preview = ""

    log_flow(run_id, "INCOMING", f'chat={chat_id}  {msg_type}  "{preview}"')

    state: dict = {"chat_id": chat_id, "run_id": run_id}

    if message.text:
        state["text"] = message.text
    elif message.voice:
        file = await context.bot.get_file(message.voice.file_id)
        data = await file.download_as_bytearray()
        state["audio_b64"] = base64.b64encode(bytes(data)).decode()
    elif message.photo:
        file = await context.bot.get_file(message.photo[-1].file_id)
        data = await file.download_as_bytearray()
        state["image_b64"] = base64.b64encode(bytes(data)).decode()
        # #17 — also capture the caption so meal_logger receives both photo + description
        caption = message.caption or ""
        state["text"] = caption
        logger.debug("Photo received with_caption=%s", bool(caption))

    config = {"configurable": {"thread_id": chat_id}}
    typing_task = asyncio.create_task(_typing_loop(context.bot, chat_id))
    try:
        result = await graph.ainvoke(state, config=config)
        reply = result.get("reply") or "I'm on it..."
        log_flow(run_id, "REPLY_SENT", f"{len(reply)} chars")
    except Exception as exc:
        logger.error("Graph error for chat_id=%s: %s", chat_id, traceback.format_exc())
        log_flow(run_id, "ERROR", f"{type(exc).__name__}: {exc}")
        reply = f"Sorry, something went wrong: {type(exc).__name__}: {exc}"
    finally:
        typing_task.cancel()

    await context.bot.send_message(chat_id=chat_id, text=reply)
    elapsed = time.monotonic() - t0
    log_flow(run_id, "DONE", f"elapsed={elapsed:.2f}s")


def build_app() -> Application:
    app = Application.builder().token(settings.TELEGRAM_BOT_TOKEN).build()
    app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, _handle_message))
    return app


def run() -> None:
    build_app().run_polling(
        allowed_updates=["message"],
        drop_pending_updates=True,
    )
