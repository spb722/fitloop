"""
workers/re_engagement.py — gentle nudge for users who have been silent.

Template-based (no LLM needed). Updates last_reengagement_sent_at.
The scheduler is responsible for checking silence duration before triggering this.
"""
from __future__ import annotations

from datetime import datetime, timezone

from db.client import get_client
from schemas import State

_sb = get_client()

_MESSAGES = [
    "Hey {name}! Just checking in — haven't heard from you in a few days. "
    "How's the training going? Whenever you're ready, I'm here to track meals, "
    "workouts, or answer any fitness questions.",

    "Hi {name}! It's been a while. Even a quick log keeps the momentum going — "
    "drop me a meal, a weight reading, or whatever you've been up to.",
]


def re_engagement_node(state: State) -> dict:
    chat_id = state["chat_id"]
    profile = state.get("profile") or {}
    name    = profile.get("name", "there")

    reply = _MESSAGES[0].format(name=name)

    _sb.table("clients").update(
        {"last_reengagement_sent_at": datetime.now(timezone.utc).isoformat()}
    ).eq("chat_id", chat_id).execute()

    return {"reply": reply, "cron_trigger": None}
