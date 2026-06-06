from __future__ import annotations

import asyncio
import base64
import logging
import traceback
from collections import deque

from telegram import Update
from telegram.ext import Application, MessageHandler, filters, ContextTypes

import settings
from graph import graph

logger = logging.getLogger(__name__)

# #20 — in-memory deduplication of update_ids (last 1000).
# TODO: Use DB-backed dedup for restart-resilience in production.
_seen_update_ids: deque = deque(maxlen=1000)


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
    state: dict = {"chat_id": chat_id}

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
        reply  = result.get("reply") or "I'm on it..."
    except Exception as exc:
        logger.error("Graph error for chat_id=%s: %s", chat_id, traceback.format_exc())
        reply = f"Sorry, something went wrong: {type(exc).__name__}: {exc}"
    finally:
        typing_task.cancel()

    await context.bot.send_message(chat_id=chat_id, text=reply)


def build_app() -> Application:
    import logging as _logging
    _logging.basicConfig(
        level=_logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    app = Application.builder().token(settings.TELEGRAM_BOT_TOKEN).build()
    app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, _handle_message))
    return app


def run() -> None:
    build_app().run_polling(
        allowed_updates=["message"],
        drop_pending_updates=True,
    )
