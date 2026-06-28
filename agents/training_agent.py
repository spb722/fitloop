"""
agents/training_agent.py — the Training tool-calling agent.

A LangGraph `create_react_agent` that reasons over the message and calls
deterministic tools to view the plan, view today's workout, log workouts, or
assign/change a plan. The LLM DECIDES; the TOOL does the DB work and the day
arithmetic. This is the worker that fixes the original bug: "what's my workout
today?" makes the agent call get_todays_workout (a READ), never assign_plan
(a WRITE).

chat_id and profile are injected via RunnableConfig — the model cannot supply
them (chat_id isolation).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig
from langchain.agents import create_agent
from langchain_core.tools import tool

import settings
from agents.common import (
    as_int as _as_int,
    chat_id_from_config,
    day_label as _day_label,
    day_window as _day_window,
    final_reply,
    get_current_date,
    make_model,
    profile_from_config,
)
from db.client import get_client
from schemas import ExerciseSet, State
from utils.history import recent_lc_history
# Reuse the existing, tested plan-assignment node as the assign_plan tool body.
from workers.plan_generator import plan_generator_node

_sb = get_client()
_PROMPT = (Path(__file__).parent.parent / "prompts" / "training_agent.md").read_text()


# --------------------------------------------------------------------------
# Internal helpers — active plan + day resolution. Deterministic, no LLM.
# --------------------------------------------------------------------------
def _active_plan(chat_id: str) -> dict | None:
    res = (
        _sb.table("user_workout_plans")
        .select("*")
        .eq("chat_id", chat_id)
        .eq("status", "active")
        .order("assigned_at", desc=True)
        .limit(1)
        .execute()
    )
    rows = res.data or []
    return rows[0] if rows else None


def _days_of(plan: dict) -> list[dict]:
    return (plan.get("plan_json") or {}).get("days") or []


def _resolve_today(plan: dict) -> dict | None:
    """Map the stored current_day pointer to one day in the split (cycling)."""
    days = _days_of(plan)
    if not days:
        return None
    cur = int(plan.get("current_day") or 1)
    idx = (cur - 1) % len(days)
    return days[idx]


def _format_day(day: dict, total_days: int) -> str:
    exercises = "; ".join(
        f"{ex.get('name', 'TBD')} {ex.get('sets', '?')}x{ex.get('reps', '?')}"
        for ex in day.get("exercises", [])
    )
    return (
        f"Day {day.get('day')}/{total_days} – {day.get('focus') or 'Training'}: "
        f"{exercises or 'rest / no exercises listed'}"
    )


def _workouts_between(chat_id: str, start: str, end: str) -> list[dict]:
    """Workouts the user actually LOGGED in a window (distinct from the plan)."""
    res = (
        _sb.table("progress_logs")
        .select("log_id, value, logged_at")
        .eq("chat_id", chat_id)
        .eq("log_type", "workout")
        .gte("logged_at", start)
        .lt("logged_at", end)
        .order("logged_at")
        .execute()
    )
    return res.data or []


def _format_session(value: dict) -> str:
    exs = ", ".join(
        f"{ex.get('exercise', '?')}"
        + (f" {ex.get('sets')}x{ex.get('reps')}" if ex.get('sets') and ex.get('reps') else "")
        + (f" @ {ex.get('weight_kg')}kg" if ex.get('weight_kg') else "")
        for ex in (value.get("exercises") or [])
    )
    label = value.get("session_label") or "session"
    return f"{label}: {exs or 'no exercises listed'}"


# --------------------------------------------------------------------------
# Tools. `config` is injected (hidden from the model); chat_id comes from it.
# --------------------------------------------------------------------------
@tool
def get_todays_workout(config: RunnableConfig = None) -> str:
    """Return ONLY today's single workout day from the user's active plan.

    Use this for "what is my workout today?". Does NOT change the plan.
    """
    chat_id = chat_id_from_config(config)
    plan = _active_plan(chat_id)
    if not plan:
        return "NO_ACTIVE_PLAN: the user has no active workout plan. Offer to create one; do not create it unless they ask."
    day = _resolve_today(plan)
    if not day:
        return "The active plan has no days defined."
    return _format_day(day, len(_days_of(plan)))


@tool
def get_active_plan(config: RunnableConfig = None) -> str:
    """Return a summary of ALL days in the user's active workout plan (read-only)."""
    chat_id = chat_id_from_config(config)
    plan = _active_plan(chat_id)
    if not plan:
        return "NO_ACTIVE_PLAN: the user has no active workout plan. Offer to create one; do not create it unless they ask."
    days = _days_of(plan)
    if not days:
        return "The active plan has no days defined."
    total = len(days)
    return "Your current plan:\n" + "\n".join(_format_day(d, total) for d in days)


@tool
def get_plan_day(day_number: int, config: RunnableConfig = None) -> str:
    """Return a specific day (by its day number) from the active plan (read-only)."""
    chat_id = chat_id_from_config(config)
    plan = _active_plan(chat_id)
    if not plan:
        return "NO_ACTIVE_PLAN: the user has no active workout plan."
    days = _days_of(plan)
    match = next((d for d in days if d.get("day") == day_number), None)
    if not match:
        return f"Day {day_number} is not in the plan (it has {len(days)} day(s))."
    return _format_day(match, len(days))


@tool
def get_workout_log(days_ago: int | str = 0, config: RunnableConfig = None) -> str:
    """Workouts the user actually LOGGED on ONE day (0=today, 1=yesterday, …).

    This is what they DID, not the planned day — use it for "what did I train
    today / yesterday?". For the prescribed workout from the plan, use
    get_todays_workout instead.
    """
    chat_id = chat_id_from_config(config)
    profile = profile_from_config(config)
    days_ago = max(0, _as_int(days_ago, 0))
    start, end = _day_window(profile, days_ago)
    rows = _workouts_between(chat_id, start, end)
    label = _day_label(days_ago)
    if not rows:
        return f"No workout logged {label}."
    return f"Logged {label}:\n" + "\n".join(f"- {_format_session(r.get('value') or {})}" for r in rows)


@tool
def get_workout_history(days_back: int | str = 7, config: RunnableConfig = None) -> str:
    """What the user LOGGED over the last `days_back` days (max 14), recent first.

    Use for "what workouts did I do last week?", training frequency, trends.
    For one day's detail use get_workout_log; for the planned workout use
    get_todays_workout.
    """
    chat_id = chat_id_from_config(config)
    profile = profile_from_config(config)
    days_back = max(1, min(14, _as_int(days_back, 7)))
    lines = [f"Last {days_back} days:"]
    for d in range(days_back):
        start, end = _day_window(profile, d)
        rows = _workouts_between(chat_id, start, end)
        if not rows:
            lines.append(f"- {_day_label(d)}: (rest / nothing logged)")
            continue
        labels = ", ".join((r.get("value") or {}).get("session_label") or "session" for r in rows)
        lines.append(f"- {_day_label(d)}: {labels} ({len(rows)} session{'s' if len(rows) > 1 else ''})")
    return "\n".join(lines)


@tool
def log_workout(
    exercises: list[ExerciseSet],
    session_label: str | None = None,
    confidence: str = "medium",
    config: RunnableConfig = None,
) -> str:
    """Log a COMPLETED workout, then advance the plan to the next day.

    Provide each exercise with sets/reps/weight where known.
    """
    chat_id = chat_id_from_config(config)
    value = {
        "exercises": [ex.model_dump() for ex in exercises],
        "session_label": session_label,
        "confidence": confidence,
    }
    _sb.table("progress_logs").insert(
        {"chat_id": chat_id, "log_type": "workout", "value": value}
    ).execute()

    # Advance the day pointer (cycling) so the next "today's workout" moves on.
    plan = _active_plan(chat_id)
    if plan:
        n = len(_days_of(plan)) or 1
        cur = int(plan.get("current_day") or 1)
        nxt = (cur % n) + 1
        (
            _sb.table("user_workout_plans")
            .update({"current_day": nxt})
            .eq("id", plan["id"])
            .eq("chat_id", chat_id)
            .execute()
        )
    names = ", ".join(ex.exercise for ex in exercises) if exercises else "workout"
    label = f" ({session_label})" if session_label else ""
    return f"Logged workout{label}: {names}."


@tool
def assign_plan(config: RunnableConfig = None) -> str:
    """Create a NEW workout plan, or CHANGE the user's current one.

    Call this ONLY when the user clearly asks to create, make, change, or
    regenerate a plan — never just to view an existing plan or today's workout.
    """
    chat_id = chat_id_from_config(config)
    profile = profile_from_config(config)
    result: dict[str, Any] = plan_generator_node({"chat_id": chat_id, "profile": profile})
    return result.get("reply", "I tried to assign a plan but got no result.")


_TOOLS = [
    get_current_date,
    get_todays_workout,
    get_active_plan,
    get_plan_day,
    get_workout_log,
    get_workout_history,
    log_workout,
    assign_plan,
]

training_agent = create_agent(
    model=make_model(settings.MODEL_STRONG),
    tools=_TOOLS,
    prompt=_PROMPT,
)


# --------------------------------------------------------------------------
# Graph node — invokes the agent, injecting chat_id/profile via config.
# --------------------------------------------------------------------------
def training_agent_node(state: State) -> dict:
    chat_id = state["chat_id"]
    profile = state.get("profile") or {}

    history = recent_lc_history(state.get("messages"), exclude_last=True)
    result = training_agent.invoke(
        {"messages": [*history, HumanMessage(content=state.get("text") or "")]},
        config={"configurable": {"chat_id": chat_id, "profile": profile, "thread_id": chat_id}},
    )
    reply = final_reply(result["messages"])
    return {
        "reply": reply,
        "stage": "active",
        "messages": [{"role": "assistant", "content": reply}],
    }
