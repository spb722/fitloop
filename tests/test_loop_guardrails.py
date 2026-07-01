"""Story 3.4 — loop guardrails: recursion cap (FR-5.1) + pending timeout (FR-5.2)."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from langgraph.errors import GraphRecursionError


def _iso(hours_ago: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat()


# ── Pending timeout routing (FR-5.2) ──────────────────────────────────────────

def test_expired_parked_flow_routes_to_clear_pending():
    from entry.triage import route_after_triage
    state = {
        "chat_id": "u1", "text": "hi",
        "stage": "awaiting_meal_confirm",
        "pending": {"worker": "nutrition_agent", "created_at": _iso(48)},
    }
    assert route_after_triage(state) == "clear_pending"


def test_fresh_parked_flow_resumes_normally():
    from entry.triage import route_after_triage
    state = {
        "chat_id": "u1", "text": "morning",
        "stage": "awaiting_weight_confirm",
        "pending": {"worker": "weight_logger", "created_at": _iso(1)},
    }
    assert route_after_triage(state) == "weight_logger"


def test_parked_flow_without_created_at_is_not_cleared():
    from entry.triage import route_after_triage
    # No created_at → cannot determine age → fail-safe: route normally
    state = {"chat_id": "u1", "text": "hi", "stage": "awaiting_workout_confirm"}
    assert route_after_triage(state) == "workout_logger"


def test_red_flag_overrides_expired_parked_flow():
    from entry.triage import route_after_triage
    state = {
        "chat_id": "u1", "text": "I have chest pain",
        "stage": "awaiting_meal_confirm",
        "pending": {"worker": "nutrition_agent", "created_at": _iso(72)},
    }
    assert route_after_triage(state) == "red_flag"


# ── clear_pending node ────────────────────────────────────────────────────────

def test_clear_pending_node_resets_state():
    from graph import clear_pending_node
    out = clear_pending_node({"chat_id": "u1", "stage": "awaiting_meal_confirm",
                              "pending": {"created_at": _iso(48)}})
    assert out["stage"] == "active"
    assert out["pending"] is None
    assert "cleared" in out["reply"].lower()


# ── Recursion cap: bot (FR-5.1) ───────────────────────────────────────────────

def _text_update(chat_id: int, text: str, update_id: int):
    message = SimpleNamespace(chat_id=chat_id, text=text, voice=None, photo=None, caption=None)
    return SimpleNamespace(update_id=update_id, message=message)


def _ctx(app_graph):
    bot = SimpleNamespace(send_message=AsyncMock(), send_chat_action=AsyncMock(), get_file=AsyncMock())
    app = SimpleNamespace(bot_data={"graph": app_graph})
    return SimpleNamespace(bot=bot, application=app)


def test_bot_sets_recursion_limit():
    import channel.telegram_in as tin
    g = MagicMock()
    g.ainvoke = AsyncMock(return_value={"reply": "ok"})
    ctx = _ctx(g)
    with patch.object(tin, "langfuse_config", MagicMock(return_value={})):
        asyncio.run(tin._handle_message(_text_update(1, "hi", 9001), ctx))
    assert g.ainvoke.call_args.kwargs["config"]["recursion_limit"] == 25


def test_bot_handles_recursion_error_gracefully(caplog):
    import channel.telegram_in as tin
    g = MagicMock()
    g.ainvoke = AsyncMock(side_effect=GraphRecursionError("limit"))
    ctx = _ctx(g)
    with patch.object(tin, "langfuse_config", MagicMock(return_value={})), \
         caplog.at_level(logging.WARNING, logger="channel.telegram_in"):
        asyncio.run(tin._handle_message(_text_update(2, "loop", 9002), ctx))
    ctx.bot.send_message.assert_awaited_once()  # user still gets a reply
    assert any("recursion" in r.getMessage().lower() for r in caplog.records)


# ── Recursion cap: cron (FR-5.1) ──────────────────────────────────────────────

def test_cron_sets_recursion_limit():
    from cron.scheduler import invoke_cron_for_user
    g = MagicMock()
    g.ainvoke = AsyncMock(return_value={"reply": "hi"})
    with patch("cron.scheduler.graph", g), patch("cron.scheduler.langfuse_config", MagicMock(return_value={})):
        invoke_cron_for_user("u1", "checkin")
    assert g.ainvoke.await_args.kwargs["config"]["recursion_limit"] == 25


def test_cron_handles_recursion_error(caplog):
    from cron.scheduler import invoke_cron_for_user
    g = MagicMock()
    g.ainvoke = AsyncMock(side_effect=GraphRecursionError("limit"))
    with patch("cron.scheduler.graph", g), \
         patch("cron.scheduler.langfuse_config", MagicMock(return_value={})), \
         caplog.at_level(logging.WARNING, logger="cron.scheduler"):
        result = invoke_cron_for_user("u1", "checkin")
    assert result is None
    assert any("recursion" in r.getMessage().lower() for r in caplog.records)
