"""Story 1.2 — bot wired to the persistent graph.

Deterministic, no real Postgres: the AsyncConnectionPool and AsyncPostgresSaver
are mocked. Covers the wiring/fallback/shutdown rows of the I/O matrix:
  - DB-set startup → pool opened once with autocommit, persistent graph built and
    held on the Application (AC #1).
  - Dev startup (no DATABASE_URL) → no pool; _handle_message uses the module graph.
  - ensure_production_persistence() invoked at startup.
  - post_shutdown closes the pool (and is a no-op when absent).
  - _handle_message casts an int chat_id to str for thread_id (AC #2).

ACs #3–#5 (state survives a real restart) require a live Postgres and are
verified manually per the story's Verification section.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import channel.telegram_in as tin


def _fake_app(bot_data=None):
    return SimpleNamespace(bot_data=bot_data if bot_data is not None else {})


# ── post_init: persistent path (DATABASE_URL set) ─────────────────────────────

def test_post_init_builds_persistent_graph_when_db_set():
    app = _fake_app()
    pool = MagicMock()
    pool.open = AsyncMock()
    pool_cls = MagicMock(return_value=pool)
    saver = object()
    saver_cls = MagicMock(return_value=saver)
    persistent_graph = object()

    with patch.object(tin.settings, "DATABASE_URL", "postgresql://localhost/db"), \
         patch.object(tin, "AsyncConnectionPool", pool_cls), \
         patch.object(tin, "AsyncPostgresSaver", saver_cls), \
         patch.object(tin, "build_graph_async", AsyncMock(return_value=persistent_graph)) as bga, \
         patch.object(tin, "ensure_production_persistence") as guard:
        asyncio.run(tin.post_init(app))

    guard.assert_called_once()
    # Pool created exactly once, with the DB URL and autocommit kwargs (AC #1).
    pool_cls.assert_called_once()
    _args, kwargs = pool_cls.call_args
    assert kwargs.get("kwargs") == {"autocommit": True}
    pool.open.assert_awaited_once()
    saver_cls.assert_called_once_with(pool)
    bga.assert_awaited_once_with(saver)
    # Persistent graph + pool held on the app for the process lifetime (AC #1).
    assert app.bot_data["graph"] is persistent_graph
    assert app.bot_data["pool"] is pool


# ── post_init: dev path (no DATABASE_URL) ─────────────────────────────────────

def test_post_init_dev_path_skips_pool_and_keeps_no_graph():
    app = _fake_app()
    pool_cls = MagicMock()

    with patch.object(tin.settings, "DATABASE_URL", ""), \
         patch.object(tin, "AsyncConnectionPool", pool_cls), \
         patch.object(tin, "build_graph_async", AsyncMock()) as bga, \
         patch.object(tin, "ensure_production_persistence") as guard:
        asyncio.run(tin.post_init(app))

    guard.assert_called_once()          # guard still runs (no-op in dev)
    pool_cls.assert_not_called()        # no pool in dev
    bga.assert_not_awaited()            # persistent graph not built
    assert "graph" not in app.bot_data  # _handle_message will fall back to module graph


# ── post_shutdown: pool lifecycle ─────────────────────────────────────────────

def test_post_shutdown_closes_pool():
    pool = MagicMock()
    pool.close = AsyncMock()
    app = _fake_app({"pool": pool})
    asyncio.run(tin.post_shutdown(app))
    pool.close.assert_awaited_once()


def test_post_shutdown_noop_without_pool():
    app = _fake_app()
    asyncio.run(tin.post_shutdown(app))  # must not raise


# ── _handle_message: str cast + active-graph selection ────────────────────────

def _text_update(chat_id: int, text: str, update_id: int = 1):
    message = SimpleNamespace(
        chat_id=chat_id, text=text, voice=None, photo=None, caption=None,
    )
    return SimpleNamespace(update_id=update_id, message=message)


def _ctx_with_graph(app_graph):
    bot = SimpleNamespace(
        send_message=AsyncMock(),
        send_chat_action=AsyncMock(),
        get_file=AsyncMock(),
    )
    app = _fake_app({"graph": app_graph} if app_graph is not None else {})
    return SimpleNamespace(bot=bot, application=app)


def test_handle_message_casts_chat_id_to_str_and_uses_app_graph():
    app_graph = MagicMock()
    app_graph.ainvoke = AsyncMock(return_value={"reply": "hi"})
    ctx = _ctx_with_graph(app_graph)
    update = _text_update(chat_id=12345, text="hello", update_id=101)

    asyncio.run(tin._handle_message(update, ctx))

    app_graph.ainvoke.assert_awaited_once()
    _args, kwargs = app_graph.ainvoke.call_args
    thread_id = kwargs["config"]["configurable"]["thread_id"]
    assert thread_id == "12345"
    assert isinstance(thread_id, str)


def test_handle_message_falls_back_to_module_graph_in_dev():
    ctx = _ctx_with_graph(None)  # no graph on the app → dev fallback
    update = _text_update(chat_id=999, text="hello", update_id=202)
    module_graph = MagicMock()
    module_graph.ainvoke = AsyncMock(return_value={"reply": "hi"})

    with patch.object(tin, "graph", module_graph):
        asyncio.run(tin._handle_message(update, ctx))

    module_graph.ainvoke.assert_awaited_once()


# ── Tracing attachment (Story 2.3) ────────────────────────────────────────────

def test_handle_message_attaches_tracing_when_enabled():
    app_graph = MagicMock()
    app_graph.ainvoke = AsyncMock(return_value={"reply": "hi"})
    ctx = _ctx_with_graph(app_graph)
    update = _text_update(chat_id=12345, text="hello", update_id=301)
    trace_frag = {"callbacks": ["H"], "metadata": {"langfuse_session_id": "12345"}}

    with patch.object(tin, "langfuse_config", MagicMock(return_value=trace_frag)):
        asyncio.run(tin._handle_message(update, ctx))

    _args, kwargs = app_graph.ainvoke.call_args
    config = kwargs["config"]
    assert config["configurable"]["thread_id"] == "12345"  # preserved
    assert config["callbacks"] == ["H"]                      # merged in
    assert config["metadata"] == {"langfuse_session_id": "12345"}


def test_handle_message_config_unchanged_when_tracing_off():
    app_graph = MagicMock()
    app_graph.ainvoke = AsyncMock(return_value={"reply": "hi"})
    ctx = _ctx_with_graph(app_graph)
    update = _text_update(chat_id=777, text="hello", update_id=302)

    with patch.object(tin, "langfuse_config", MagicMock(return_value={})):
        asyncio.run(tin._handle_message(update, ctx))

    _args, kwargs = app_graph.ainvoke.call_args
    # tracing off → no callbacks/metadata; recursion_limit guardrail still set
    assert kwargs["config"] == {"configurable": {"thread_id": "777"}, "recursion_limit": 25}
