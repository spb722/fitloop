"""
agents/common.py — shared helpers for the tool-calling agents.

Two agents (Nutrition, Training) are built with LangGraph's `create_react_agent`.
Each agent's tools must act on exactly one user's data. The user identity
(`chat_id`) and their `profile` are NEVER passed by the LLM — that would break
chat_id isolation. Instead the wrapping node injects them into the agent's
RunnableConfig, and tools read them back out via the helpers below.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI

import settings


def make_model(model_name: str | None = None) -> ChatOpenAI:
    """A plain (un-structured) chat model; create_react_agent binds tools to it."""
    return ChatOpenAI(
        model=model_name or settings.MODEL_FAST,
        base_url=settings.GROQ_BASE_URL,
        api_key=settings.GROQ_API_KEY,
    )


def chat_id_from_config(config: RunnableConfig | None) -> str:
    """Read the injected chat_id. Raises if absent — the isolation guard.

    The LLM cannot supply this; it is injected by the agent node. A missing
    chat_id means a wiring bug, and we fail loudly rather than touch the DB
    without a user scope.
    """
    cid = ((config or {}).get("configurable") or {}).get("chat_id")
    if not cid:
        raise ValueError("chat_id missing from agent config — refusing to run tool unscoped")
    return cid


def profile_from_config(config: RunnableConfig | None) -> dict[str, Any]:
    """Read the injected user profile (may be empty)."""
    return ((config or {}).get("configurable") or {}).get("profile") or {}


# --------------------------------------------------------------------------
# Shared date helpers used by both agents' history/summary tools.
# The LLM supplies a relative day offset; CODE computes the actual UTC window.
# --------------------------------------------------------------------------
def as_int(value: Any, default: int = 0) -> int:
    """Coerce a tool arg to int. Some models emit numbers as strings ("1"),
    which Groq's schema validator rejects against a bare int param — so tools
    accept int|str and normalise here."""
    try:
        return int(str(value).strip())
    except (ValueError, TypeError):
        return default


def day_window(profile: dict | None, days_ago: int = 0) -> tuple[str, str]:
    """UTC ISO bounds for the local day `days_ago` days before today."""
    tz_offset = (profile or {}).get("tz_offset_hours", 0)
    local_now = datetime.now(timezone.utc) + timedelta(hours=tz_offset)
    local_midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days_ago)
    start_utc = local_midnight - timedelta(hours=tz_offset)
    return start_utc.isoformat(), (start_utc + timedelta(days=1)).isoformat()


def day_label(days_ago: int) -> str:
    return {0: "today", 1: "yesterday"}.get(days_ago, f"{days_ago} days ago")


# Markers of a model "meta/refusal" final message — llama sometimes emits these
# even after a tool ran successfully. When we see one and a tool DID return
# substantive output, we surface the tool output instead of the model's text.
_REFUSAL_MARKERS = (
    "i can't", "i cannot", "i'm not able", "i am not able",
    "isn't based on a function", "isn't a function call", "not a function call",
    "as an ai", "don't have the ability", "do not have the ability",
    "additional functionality beyond", "can't perform", "cannot perform",
    "can't help with that", "cannot help with that",
)


def final_reply(messages: list) -> str:
    """Pick the user-facing reply from an agent's message list.

    Prefers the model's final text, but if that text is empty or looks like a
    meta/refusal message AND a tool returned real output, returns the tool
    output — so a successful tool call never surfaces as "I can't do that".
    """
    ai_text = ""
    last_tool_text = ""
    for m in messages or []:
        mtype = getattr(m, "type", "")
        content = getattr(m, "content", "") or ""
        if not isinstance(content, str):
            continue
        if mtype == "tool" and content.strip():
            last_tool_text = content
        elif mtype == "ai" and content.strip():
            ai_text = content
    low = ai_text.strip().lower()
    looks_bad = (not ai_text.strip()) or any(mk in low for mk in _REFUSAL_MARKERS)
    if looks_bad and last_tool_text:
        return last_tool_text
    return ai_text or last_tool_text or "Done."


@tool
def get_current_date(config: RunnableConfig = None) -> str:
    """Return the user's current local date and weekday.

    Call this FIRST for any date-relative question ("yesterday", "this week")
    so you know what "today" is, then read the right day(s) with the day or
    history tools.
    """
    profile = profile_from_config(config)
    tz = (profile or {}).get("tz_offset_hours", 0)
    local_now = datetime.now(timezone.utc) + timedelta(hours=tz)
    return f"Today is {local_now:%Y-%m-%d (%A)} (user timezone UTC{tz:+d})."
