from __future__ import annotations

import asyncio
import base64
import logging
import random
import string
import time
import traceback
from collections import deque

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.errors import GraphRecursionError
from psycopg_pool import AsyncConnectionPool
from telegram import Update
from telegram.ext import Application, MessageHandler, filters, ContextTypes

import settings
from graph import build_graph_async, ensure_production_persistence, graph
from utils.eval import eval_coach_reply
from utils.logger import log_flow
from utils.tracing import langfuse_config, langfuse_trace_id

# Coaching-class turns whose replies are worth judging (out-of-band eval).
_EVAL_INTENTS = frozenset({"coaching", "progress", "checkin_reply"})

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

    # Merge LangFuse tracing (callbacks + trace metadata) when enabled; a strict
    # no-op ({}) when off, leaving the config identical to pre-tracing behavior.
    config = {
        "configurable": {"thread_id": chat_id},
        "recursion_limit": 25,  # loop guardrail (FR-5.1)
        **langfuse_config(chat_id, run_id),
    }
    # Persistent graph (AsyncPostgresSaver) is wired onto the app at startup when
    # DATABASE_URL is set; otherwise fall back to the module-level MemorySaver
    # graph (dev). chat_id is already str() above, so thread_id stays consistent.
    active_graph = context.application.bot_data.get("graph") or graph
    typing_task = asyncio.create_task(_typing_loop(context.bot, chat_id))
    eval_intent = None  # coaching-class intent → judge this turn (set on success)
    try:
        result = await active_graph.ainvoke(state, config=config)
        reply = result.get("reply") or "I'm on it..."
        eval_intent = result.get("intent")  # captured for post-send eval
        log_flow(run_id, "REPLY_SENT", f"{len(reply)} chars")
    except GraphRecursionError as exc:
        logger.warning("recursion_limit hit for chat_id=%s: %s", chat_id, exc)
        log_flow(run_id, "RECURSION_LIMIT", str(exc))
        reply = "That got a bit tangled on my end — could you rephrase and try again?"
    except Exception as exc:
        logger.error("Graph error for chat_id=%s: %s", chat_id, traceback.format_exc())
        log_flow(run_id, "ERROR", f"{type(exc).__name__}: {exc}")
        reply = f"Sorry, something went wrong: {type(exc).__name__}: {exc}"
    finally:
        typing_task.cancel()

    await context.bot.send_message(chat_id=chat_id, text=reply)
    elapsed = time.monotonic() - t0
    log_flow(run_id, "DONE", f"elapsed={elapsed:.2f}s")

    # Out-of-band coach eval (FR-8.5): scheduled AFTER the reply is sent, never
    # awaited — zero added reply latency. Only judge coaching-class turns; no-op
    # when tracing off. The score attaches to the run's trace via the deterministic
    # trace id (seeded by run_id), matching the handler's trace (Story 5.3).
    if settings.ENABLE_TRACING and eval_intent in _EVAL_INTENTS:
        asyncio.create_task(
            eval_coach_reply(langfuse_trace_id(run_id), state.get("text") or "", reply)
        )


async def post_init(app: Application) -> None:
    """Startup hook: build the durable graph once for the process lifetime.

    When DATABASE_URL is set, open a single AsyncConnectionPool (autocommit —
    required by Psycopg 3 for the LangGraph checkpointer) and compile the graph
    with an AsyncPostgresSaver via build_graph_async. The pool and graph are held
    on app.bot_data for the lifetime of the process — never per message (AD-6).
    When DATABASE_URL is unset, leave bot_data["graph"] absent so _handle_message
    falls back to the module-level MemorySaver graph (dev ergonomics).
    """
    ensure_production_persistence()  # raises SystemExit in prod if DATABASE_URL unset
    if settings.DATABASE_URL:
        pool = AsyncConnectionPool(
            settings.DATABASE_URL,
            kwargs={"autocommit": True},
            open=False,  # opening in __init__ is deprecated in psycopg_pool
        )
        await pool.open()
        checkpointer = AsyncPostgresSaver(pool)
        app.bot_data["graph"] = await build_graph_async(checkpointer)
        app.bot_data["pool"] = pool
        logger.info("Bot graph: AsyncPostgresSaver (persistent)")
    else:
        logger.warning(
            "DATABASE_URL unset — bot using module-level MemorySaver graph "
            "(conversation state is NOT persistent across restarts)."
        )


async def post_shutdown(app: Application) -> None:
    """Shutdown hook: close the connection pool so no connections leak."""
    pool = app.bot_data.get("pool")
    if pool is not None:
        await pool.close()
        logger.info("Closed AsyncConnectionPool")


def build_app() -> Application:
    app = (
        Application.builder()
        .token(settings.TELEGRAM_BOT_TOKEN)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )
    app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, _handle_message))
    return app


def run() -> None:
    build_app().run_polling(
        allowed_updates=["message"],
        drop_pending_updates=True,
    )
