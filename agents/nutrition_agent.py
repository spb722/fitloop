"""
agents/nutrition_agent.py — the Nutrition tool-calling agent.

A LangGraph `create_react_agent` that reasons over the message and calls
deterministic tools. The LLM DECIDES which tool + args; the TOOL (plain code)
does the DB read/write and the macro arithmetic. The LLM never totals macros
and never writes to Supabase directly.

chat_id and profile are injected via RunnableConfig by `nutrition_agent_node`
— the model cannot supply them (chat_id isolation).
"""
from __future__ import annotations

from pathlib import Path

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
from schemas import FoodItem, State
from utils.history import recent_lc_history

_sb = get_client()
_PROMPT = (Path(__file__).parent.parent / "prompts" / "nutrition_agent.md").read_text()


# --------------------------------------------------------------------------
# Internal helper — meal query for a window, scoped by chat_id.
# --------------------------------------------------------------------------
def _meals_between(chat_id: str, start: str, end: str) -> list[dict]:
    res = (
        _sb.table("progress_logs")
        .select("log_id, value, logged_at")
        .eq("chat_id", chat_id)
        .eq("log_type", "meal")
        .gte("logged_at", start)
        .lt("logged_at", end)
        .order("logged_at")
        .execute()
    )
    return res.data or []


_MICROS = ("fiber_g", "sugar_g", "sodium_mg", "sat_fat_g", "calcium_mg", "iron_mg")


def _totals(foods: list[FoodItem]) -> dict:
    """Sum macros (always) + micros (only those present). Arithmetic = code."""

    def s(attr: str) -> float:
        return round(sum(getattr(f, attr, None) or 0 for f in foods), 1)

    totals = {
        "calories": s("calories"),
        "protein_g": s("protein_g"),
        "carbs_g": s("carbs_g"),
        "fat_g": s("fat_g"),
    }
    for micro in _MICROS:
        val = s(micro)
        if val:
            totals[micro] = val
    return totals


# --------------------------------------------------------------------------
# Pending-meal stash — a DB-backed scratch row (log_type='pending_meal') that
# holds a photo-extracted meal across the clarify/confirm turn, so the
# structured foods survive without re-analysing the image. chat_id-scoped.
# --------------------------------------------------------------------------
def _clear_pending(chat_id: str) -> None:
    (
        _sb.table("progress_logs")
        .delete()
        .eq("chat_id", chat_id)
        .eq("log_type", "pending_meal")
        .execute()
    )


def _get_pending(chat_id: str) -> dict | None:
    res = (
        _sb.table("progress_logs")
        .select("log_id, value")
        .eq("chat_id", chat_id)
        .eq("log_type", "pending_meal")
        .order("logged_at", desc=True)
        .limit(1)
        .execute()
    )
    rows = res.data or []
    return rows[0] if rows else None


def has_pending_meal(chat_id: str) -> bool:
    return _get_pending(chat_id) is not None


# --------------------------------------------------------------------------
# Tools. `config` is injected (hidden from the model); chat_id comes from it.
# --------------------------------------------------------------------------
@tool
def get_day_summary(days_ago: int | str = 0, config: RunnableConfig = None) -> str:
    """Meals + totals for ONE day. days_ago: 0=today, 1=yesterday, 2=two days ago, etc.

    Returns each meal (with its id), the day's calorie/protein/carb/fat totals,
    and how they compare to the user's targets. Call with days_ago=0 BEFORE
    logging to see today's meals and decide new-meal-vs-correction. Use this for
    "what did I eat today / yesterday?".
    """
    chat_id = chat_id_from_config(config)
    profile = profile_from_config(config)
    days_ago = max(0, _as_int(days_ago, 0))
    start, end = _day_window(profile, days_ago)
    meals = _meals_between(chat_id, start, end)
    label = _day_label(days_ago)
    if not meals:
        return f"No meals logged {label}."
    cal = prot = carb = fat = 0.0
    lines = [f"Meals {label}:"]
    for m in meals:
        v = m.get("value") or {}
        t = v.get("totals") or {}
        cal += t.get("calories", 0) or 0
        prot += t.get("protein_g", 0) or 0
        carb += t.get("carbs_g", 0) or 0
        fat += t.get("fat_g", 0) or 0
        foods = ", ".join(fi.get("name", "?") for fi in v.get("foods", []))
        lines.append(
            f"- id={m['log_id']} | {v.get('meal_label') or 'meal'} | {foods} | "
            f"{(t.get('calories') or 0):.0f} kcal"
        )
    lines.append(f"Totals {label}: {cal:.0f} kcal, {prot:.0f}g protein, {carb:.0f}g carbs, {fat:.0f}g fat.")
    tgt = profile.get("target_calories")
    if tgt:
        diff = cal - tgt
        lines.append(
            f"Target: {tgt} kcal, {profile.get('target_protein_g', '?')}g protein — "
            f"{'over' if diff > 0 else 'under'} by {abs(diff):.0f} kcal."
        )
    return "\n".join(lines)


@tool
def get_meal_history(days_back: int | str = 7, config: RunnableConfig = None) -> str:
    """Per-day calorie/protein totals for the last `days_back` days (max 14), recent first.

    Use for ranges/trends: "this week", "last few days", "how have I been eating?".
    For one day's full detail use get_day_summary instead.
    """
    chat_id = chat_id_from_config(config)
    profile = profile_from_config(config)
    days_back = max(1, min(14, _as_int(days_back, 7)))
    lines = [f"Last {days_back} days:"]
    for d in range(days_back):
        start, end = _day_window(profile, d)
        meals = _meals_between(chat_id, start, end)
        if not meals:
            lines.append(f"- {_day_label(d)}: (nothing logged)")
            continue
        cal = sum((((m.get("value") or {}).get("totals") or {}).get("calories", 0) or 0) for m in meals)
        prot = sum((((m.get("value") or {}).get("totals") or {}).get("protein_g", 0) or 0) for m in meals)
        lines.append(f"- {_day_label(d)}: {cal:.0f} kcal, {prot:.0f}g protein ({len(meals)} meals)")
    return "\n".join(lines)


@tool
def log_meal(
    foods: list[FoodItem],
    meal_label: str | None = None,
    confidence: str = "medium",
    config: RunnableConfig = None,
) -> str:
    """Record a meal. This is how you log ANY meal, including from a photo.

    Provide each food separately with its per-item macros (calories, protein_g,
    carbs_g, fat_g) and easy micros (fiber_g, sugar_g, sodium_mg, sat_fat_g) —
    do NOT total them. Set `confidence` honestly (high/medium/low). Include
    `meal_label` (breakfast/lunch/dinner/snack) if known; otherwise omit it.

    Policy is enforced in code, not by you: if confidence is LOW the meal is held
    for the user to confirm; otherwise it is logged immediately. So just call
    this with your best estimate and an honest confidence — don't ask the user
    yourself unless the meal is held.
    """
    chat_id = chat_id_from_config(config)
    totals = _totals(foods)
    value = {
        "foods": [f.model_dump() for f in foods],
        "totals": totals,
        "confidence": confidence,
        "meal_label": meal_label,
    }
    items = ", ".join(f.name for f in foods) if foods else "meal"

    # Code-enforced policy: only LOW confidence holds for confirmation.
    if str(confidence).lower().startswith("low"):
        _clear_pending(chat_id)
        _sb.table("progress_logs").insert(
            {"chat_id": chat_id, "log_type": "pending_meal", "value": value}
        ).execute()
        return (
            f"I think this is {items} ≈ {totals['calories']:.0f} kcal, "
            f"{totals['protein_g']:.0f}g protein — but I'm not fully sure. "
            f"Reply 'yes' to log it, or tell me what it should be."
        )

    _sb.table("progress_logs").insert(
        {"chat_id": chat_id, "log_type": "meal", "value": value}
    ).execute()
    label = f"{meal_label}: " if meal_label else ""
    return (
        f"Logged {label}{items} ≈ {totals['calories']:.0f} kcal, "
        f"{totals['protein_g']:.0f}g protein."
    )


@tool
def update_meal(
    target_log_id: str,
    foods: list[FoodItem],
    meal_label: str | None = None,
    confidence: str = "medium",
    config: RunnableConfig = None,
) -> str:
    """Correct or replace an EXISTING meal already logged today.

    target_log_id MUST be an id returned by get_day_summary — never invent one.
    Provide the full corrected food list (per-item macros, not totals).
    """
    chat_id = chat_id_from_config(config)
    totals = _totals(foods)
    value = {
        "foods": [f.model_dump() for f in foods],
        "totals": totals,
        "confidence": confidence,
        "meal_label": meal_label,
    }
    (
        _sb.table("progress_logs")
        .update({"value": value})
        .eq("log_id", target_log_id)
        .eq("chat_id", chat_id)  # guard: never edit another user's row
        .execute()
    )
    return f"Updated that meal ≈ {totals['calories']:.0f} kcal, {totals['protein_g']:.0f}g protein."


@tool
def commit_meal(meal_label: str | None = None, config: RunnableConfig = None) -> str:
    """Log the currently STAGED meal (after the user confirms).

    Reads the staged meal, logs it (using meal_label if the staged one was
    unknown), and clears the stash. Call this only once the user has confirmed.
    """
    chat_id = chat_id_from_config(config)
    pending = _get_pending(chat_id)
    if not pending:
        return "Nothing is staged to log. Stage a meal first (or just log it directly)."
    value = dict(pending.get("value") or {})
    if meal_label:
        value["meal_label"] = meal_label
    # Convert the pending row into a real meal in place.
    (
        _sb.table("progress_logs")
        .update({"log_type": "meal", "value": value})
        .eq("log_id", pending["log_id"])
        .eq("chat_id", chat_id)
        .execute()
    )
    totals = value.get("totals") or {}
    label = value.get("meal_label") or "meal"
    return (
        f"Logged {label}: ≈ {(totals.get('calories') or 0):.0f} kcal, "
        f"{(totals.get('protein_g') or 0):.0f}g protein."
    )


@tool
def discard_staged_meal(config: RunnableConfig = None) -> str:
    """Discard the currently staged (un-logged) meal, e.g. if the user says
    'never mind' or it was wrong."""
    chat_id = chat_id_from_config(config)
    _clear_pending(chat_id)
    return "Discarded the staged meal. Nothing was logged."


@tool
def get_nutrition_targets(config: RunnableConfig = None) -> str:
    """Return the user's daily calorie and macro targets (computed at onboarding).

    Use this to plan meals or compare against what they have eaten.
    """
    profile = profile_from_config(config)
    if not profile:
        return "No targets available — the user may not have finished onboarding."
    return (
        f"Daily targets — calories: {profile.get('target_calories', '?')} kcal, "
        f"protein: {profile.get('target_protein_g', '?')}g, "
        f"fat: {profile.get('target_fat_g', '?')}g, "
        f"carbs: {profile.get('target_carbs_g', '?')}g. "
        f"Goal: {profile.get('goal', '?')}. "
        f"Dietary preference: {profile.get('dietary_pref', 'none')}."
    )


_TOOLS = [
    get_current_date,
    get_day_summary,
    get_meal_history,
    log_meal,
    update_meal,
    commit_meal,
    discard_staged_meal,
    get_nutrition_targets,
]

nutrition_agent = create_agent(
    model=make_model(settings.MODEL_FAST),
    tools=_TOOLS,
    prompt=_PROMPT,
)


# --------------------------------------------------------------------------
# Graph node — invokes the agent, injecting chat_id/profile via config.
# --------------------------------------------------------------------------
def nutrition_agent_node(state: State) -> dict:
    chat_id = state["chat_id"]
    profile = state.get("profile") or {}

    content: list = [{"type": "text", "text": state.get("text") or "(see attached image)"}]
    if state.get("image_b64"):
        content.append(
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{state['image_b64']}"}}
        )

    history = recent_lc_history(state.get("messages"), exclude_last=True)
    result = nutrition_agent.invoke(
        {"messages": [*history, HumanMessage(content=content)]},
        config={"configurable": {"chat_id": chat_id, "profile": profile, "thread_id": chat_id}},
    )
    reply = final_reply(result["messages"])

    # If the agent staged a meal awaiting confirmation, PARK the flow so the
    # user's next reply ("dinner" / "yes") routes straight back here (triage's
    # awaiting_meal_confirm gate), not through the classifier.
    stage = "awaiting_meal_confirm" if has_pending_meal(chat_id) else "active"
    return {
        "reply": reply,
        "stage": stage,
        "messages": [{"role": "assistant", "content": reply}],
    }
