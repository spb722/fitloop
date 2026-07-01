"""
meal_logger.py — the meal-logging worker node.

ONE worker, both modalities: Gemini reads whatever arrived (text and/or a
food photo) and returns a MealDecision. This node then EXECUTES that decision
against Supabase.

The whole design principle in one place:
  - Gemini DECIDES (insert / update / clarify) and ESTIMATES per-food macros.
  - The node CODE does the math (summing), the DB writes, and the reply.
Gemini never writes to the database and never totals anything.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

import settings
from db.client import get_client
from schemas import FoodItem, MealDecision, State
from utils.logger import log_flow

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------
# Clients (lazy singleton via db.client).
# --------------------------------------------------------------------------
_sb = get_client()

_PROMPT = (Path(__file__).parent.parent / "prompts" / "meal_logger.md").read_text()

# Set to whichever Gemini model you prefer; structured output + vision needed.
_llm = ChatOpenAI(model=settings.MODEL_FAST, base_url=settings.GROQ_BASE_URL, api_key=settings.GROQ_API_KEY).with_structured_output(MealDecision)


# --------------------------------------------------------------------------
# Deterministic helpers — plain code, no LLM.
# --------------------------------------------------------------------------
def _day_bounds(profile: dict | None) -> tuple[str, str]:
    """UTC ISO bounds for 'today' in the user's timezone (UTC if unknown)."""
    tz_offset = (profile or {}).get("tz_offset_hours", 0)
    local_now = datetime.now(timezone.utc) + timedelta(hours=tz_offset)
    local_midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    start_utc = local_midnight - timedelta(hours=tz_offset)
    return start_utc.isoformat(), (start_utc + timedelta(days=1)).isoformat()


def _todays_meals(chat_id: str, profile: dict | None) -> list[dict]:
    start, end = _day_bounds(profile)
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


def _sum(foods: list[FoodItem]) -> dict:
    """Macro totals are arithmetic — so the CODE does it, never the LLM."""
    return {
        "calories": round(sum(f.calories for f in foods), 1),
        "protein_g": round(sum(f.protein_g for f in foods), 1),
        "carbs_g": round(sum(f.carbs_g for f in foods), 1),
        "fat_g": round(sum(f.fat_g for f in foods), 1),
    }


def _meal_value(decision: MealDecision, totals: dict) -> dict:
    return {
        "foods": [f.model_dump() for f in decision.foods],
        "totals": totals,
        "confidence": decision.confidence,
        "meal_label": decision.meal_label,
    }


def _format_reply(decision: MealDecision, totals: dict, day: dict) -> str:
    items = ", ".join(f"{f.quantity} {f.name}" for f in decision.foods)
    flag = "" if decision.confidence == "high" else f" (est. · {decision.confidence} confidence)"
    return (
        f"Logged: {items} \u2248 {totals['calories']:.0f} kcal, "
        f"{totals['protein_g']:.0f}g protein{flag}.\n"
        f"Today so far: {day['calories']:.0f} kcal, {day['protein_g']:.0f}g protein."
    )


# --------------------------------------------------------------------------
# The node.
# --------------------------------------------------------------------------
def meal_logger_node(state: State) -> dict:
    chat_id = state["chat_id"]
    profile = state.get("profile")

    # 1) Load context: today's meals so far (how Gemini tells new vs correction).
    todays = _todays_meals(chat_id, profile)
    today_context = "TODAY'S MEALS ALREADY LOGGED:\n" + (
        "\n".join(
            f"- id={m['log_id']} | {m['value'].get('meal_label') or 'meal'} | "
            f"{', '.join(fi['name'] for fi in m['value'].get('foods', []))}"
            for m in todays
        )
        or "- (none yet today)"
    )

    # 2) Build the multimodal message and let Gemini DECIDE + ESTIMATE.
    content: list = [{"type": "text", "text": state.get("text") or "(see attached image)"}]
    if state.get("image_b64"):
        content.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{state['image_b64']}"},
            }
        )

    decision: MealDecision = _llm.invoke(
        [
            SystemMessage(content=f"{_PROMPT}\n\n{today_context}"),
            HumanMessage(content=content),
        ]
    )

    run_id = state.get("run_id", "??????")
    # 3) EXECUTE the decision — deterministic from here on.
    if decision.action == "clarify":
        log_flow(run_id, "MEAL_LOG", "action=clarify  waiting for user confirmation")
        # Park the conversation; the triage gate routes the next reply back here.
        return {
            "reply": decision.clarify_question,
            "stage": "awaiting_meal_confirm",
            "pending": {"worker": "nutrition_agent",
                        "created_at": datetime.now(timezone.utc).isoformat()},
        }

    totals = _sum(decision.foods)
    value = _meal_value(decision, totals)

    if decision.action == "update" and decision.target_log_id:
        (
            _sb.table("progress_logs")
            .update({"value": value})
            .eq("log_id", decision.target_log_id)
            .eq("chat_id", chat_id)  # guard: never edit another user's row
            .execute()
        )
    else:  # insert (also the safe fallback if an update lost its target)
        _sb.table("progress_logs").insert(
            {"chat_id": chat_id, "log_type": "meal", "value": value}
        ).execute()

    food_names = ", ".join(f.name for f in decision.foods) if decision.foods else "?"
    log_flow(run_id, "MEAL_LOG", f"action={decision.action}  foods=[{food_names}]  kcal≈{totals['calories']:.0f}")
    # 4) Recompute the running daily total and reply.
    refreshed = _todays_meals(chat_id, profile)
    day = {
        "calories": round(sum(m["value"]["totals"]["calories"] for m in refreshed), 1),
        "protein_g": round(sum(m["value"]["totals"]["protein_g"] for m in refreshed), 1),
    }
    return {"reply": _format_reply(decision, totals, day), "stage": "active"}
