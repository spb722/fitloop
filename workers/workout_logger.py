"""
workers/workout_logger.py — workout-logging worker node.

Pattern: Gemini DECIDES (new_session/edit_set/clarify), code EXECUTES.
Gemini never writes to the database.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

import settings
from db.client import get_client
from schemas import State, WorkoutDecision
from utils.logger import log_flow

_sb = get_client()
_PROMPT = (Path(__file__).parent.parent / "prompts" / "workout_logger.md").read_text()
_llm = ChatOpenAI(model=settings.MODEL_FAST, base_url=settings.GROQ_BASE_URL, api_key=settings.GROQ_API_KEY).with_structured_output(WorkoutDecision)


def _todays_workout_logs(chat_id: str) -> list[dict]:
    now = datetime.now(timezone.utc)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    end = (now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).isoformat()
    res = (
        _sb.table("progress_logs")
        .select("log_id, value, logged_at")
        .eq("chat_id", chat_id)
        .eq("log_type", "workout")
        .gte("logged_at", start)
        .lt("logged_at", end)
        .order("logged_at", desc=True)
        .execute()
    )
    return res.data or []


def _format_exercises(decision: WorkoutDecision) -> str:
    parts = []
    for ex in decision.exercises:
        desc = ex.exercise
        if ex.sets and ex.reps:
            desc += f" {ex.sets}×{ex.reps}"
            if ex.weight_kg:
                desc += f" @ {ex.weight_kg}kg"
        elif ex.reps:
            desc += f" {ex.reps} reps"
        parts.append(desc)
    return ", ".join(parts) if parts else "workout"


def workout_logger_node(state: State) -> dict:
    chat_id = state["chat_id"]

    todays = _todays_workout_logs(chat_id)
    today_context = "TODAY'S WORKOUT LOGS:\n" + (
        "\n".join(
            f"- id={r['log_id']} | {r['value'].get('session_label', 'session')} | "
            f"{len(r['value'].get('exercises', []))} exercises"
            for r in todays
        )
        or "- (none yet today)"
    )

    decision: WorkoutDecision = _llm.invoke(
        [
            SystemMessage(content=f"{_PROMPT}\n\n{today_context}"),
            HumanMessage(content=[{"type": "text", "text": state.get("text") or ""}]),
        ]
    )

    run_id = state.get("run_id", "??????")
    if decision.action == "clarify":
        question = decision.clarify_question or 'Could you describe your workout? E.g. "30 min run" or "chest day, 3 sets bench press".'
        logger.info("Workout clarify action: %s", "custom" if decision.clarify_question else "default")
        log_flow(run_id, "WORKOUT_LOG", "action=clarify  waiting for user confirmation")
        return {
            "reply": question,
            "stage": "awaiting_workout_confirm",
            "pending": {"worker": "workout_logger",
                        "created_at": datetime.now(timezone.utc).isoformat()},
        }

    value = {
        "exercises": [ex.model_dump() for ex in decision.exercises],
        "session_label": decision.session_label,
        "confidence": decision.confidence,
    }

    exercises_summary = _format_exercises(decision)
    if decision.action == "edit_set" and decision.target_log_id:
        (
            _sb.table("progress_logs")
            .update({"value": value})
            .eq("log_id", decision.target_log_id)
            .eq("chat_id", chat_id)
            .execute()
        )
        log_flow(run_id, "WORKOUT_LOG", f"action=edit  {exercises_summary[:80]}")
        reply = f"Updated workout: {exercises_summary}."
    else:
        _sb.table("progress_logs").insert(
            {"chat_id": chat_id, "log_type": "workout", "value": value}
        ).execute()
        label = f" ({decision.session_label})" if decision.session_label else ""
        log_flow(run_id, "WORKOUT_LOG", f"action=insert  {exercises_summary[:80]}")
        reply = f"Logged workout{label}: {exercises_summary}."

    return {"reply": reply, "stage": "active"}
