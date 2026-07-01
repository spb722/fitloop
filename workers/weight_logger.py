"""workers/weight_logger.py — weight-logging worker. LLM decides, code executes."""
from __future__ import annotations
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
import settings
from db.client import get_client
from schemas import State, WeightDecision
from utils.logger import log_flow

logger = logging.getLogger(__name__)

_sb = get_client()
_PROMPT = (Path(__file__).parent.parent / "prompts" / "weight_logger.md").read_text()
_llm = ChatOpenAI(model=settings.MODEL_FAST, base_url=settings.GROQ_BASE_URL, api_key=settings.GROQ_API_KEY).with_structured_output(WeightDecision)


def _todays_weight_logs(chat_id: str) -> list[dict]:
    now = datetime.now(timezone.utc)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    end = (now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).isoformat()
    res = (
        _sb.table("progress_logs")
        .select("log_id, value, logged_at")
        .eq("chat_id", chat_id)
        .eq("log_type", "weight")
        .gte("logged_at", start)
        .lt("logged_at", end)
        .order("logged_at", desc=True)
        .execute()
    )
    return res.data or []


def weight_logger_node(state: State) -> dict:
    chat_id = state["chat_id"]
    todays = _todays_weight_logs(chat_id)
    today_context = "TODAY'S WEIGHT LOGS:\n" + (
        "\n".join(f"- id={r['log_id']} | {r['value'].get('weight_kg')} kg" for r in todays)
        or "- (none yet today)"
    )
    decision: WeightDecision = _llm.invoke([
        SystemMessage(content=f"{_PROMPT}\n\n{today_context}"),
        HumanMessage(content=[{"type": "text", "text": state.get("text") or ""}]),
    ])

    run_id = state.get("run_id", "??????")
    if decision.action == "clarify":
        question = decision.clarify_question or 'Could you clarify your weight? E.g. "72 kg" or "158 lbs".'
        logger.info("Weight clarify action: %s", "custom" if decision.clarify_question else "default")
        log_flow(run_id, "WEIGHT_LOG", "action=clarify  waiting for user confirmation")
        return {
            "reply": question,
            "stage": "awaiting_weight_confirm",
            "pending": {"worker": "weight_logger",
                        "created_at": datetime.now(timezone.utc).isoformat()},
        }

    raw_value = decision.weight_kg or 0.0
    unit = decision.unit
    # Single conversion: LLM returns user's stated unit; code converts to kg once.
    if unit == "lbs":
        weight_kg = round(raw_value * 0.453592, 2)
    else:
        weight_kg = raw_value
    logger.debug("Weight: %.1f %s → %.1f kg", raw_value, unit, weight_kg)
    value = {"weight_kg": weight_kg, "unit": decision.unit, "confidence": decision.confidence}

    if decision.action == "update" and decision.target_log_id:
        _sb.table("progress_logs").update({"value": value}).eq("log_id", decision.target_log_id).eq("chat_id", chat_id).execute()
        log_flow(run_id, "WEIGHT_LOG", f"action=update  {weight_kg} kg  (from {raw_value} {unit})")
        reply = f"Updated: {weight_kg} kg logged."
    else:
        _sb.table("progress_logs").insert({"chat_id": chat_id, "log_type": "weight", "value": value}).execute()
        flag = "" if decision.confidence == "high" else f" (est. · {decision.confidence})"
        log_flow(run_id, "WEIGHT_LOG", f"action=insert  {weight_kg} kg  (from {raw_value} {unit})")
        reply = f"Logged: {weight_kg} kg{flag}."

    return {"reply": reply, "stage": "active"}
