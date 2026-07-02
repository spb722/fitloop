"""workers/weekly_summary.py — weekly progress summary. LLM-generated."""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
from pathlib import Path
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
import settings
from db.client import get_client
from schemas import State

_sb = get_client()
_PROMPT = (Path(__file__).parent.parent / "prompts" / "weekly_summary.md").read_text()
_llm = ChatOpenAI(model=settings.MODEL_FAST, base_url=settings.GROQ_BASE_URL, api_key=settings.GROQ_API_KEY)


def _week_logs(chat_id: str) -> list[dict]:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    res = (
        _sb.table("progress_logs")
        .select("log_type, value, logged_at")
        .eq("chat_id", chat_id)
        .gte("logged_at", cutoff)
        .order("logged_at")
        .execute()
    )
    return res.data or []


def _build_context(profile: dict | None, logs: list[dict]) -> str:
    p = profile or {}
    meals    = [row for row in logs if row["log_type"] == "meal"]
    workouts = [row for row in logs if row["log_type"] == "workout"]
    weights  = [row for row in logs if row["log_type"] == "weight"]
    lines = [
        f"Name: {p.get('name', 'the user')} | Goal: {p.get('goal', 'unknown')}",
        f"Target: {p.get('target_calories', 'unknown')} kcal, {p.get('target_protein_g', 'unknown')}g protein",
        "",
        f"Logs this week ({len(logs)} total):",
    ]
    if meals:
        avg_cal = round(sum(m["value"].get("totals", {}).get("calories", 0) for m in meals) / len(meals), 0)
        lines.append(f"  Meals logged: {len(meals)} (avg ~{avg_cal} kcal)")
    else:
        lines.append("  Meals logged: 0")
    if workouts:
        exs = {e.get("exercise", "") for w in workouts for e in w["value"].get("exercises", [])}
        lines.append(f"  Workouts: {len(workouts)} sessions | {', '.join(exs)}")
    else:
        lines.append("  Workouts: 0 sessions")
    if weights:
        lines.append(f"  Weight: {weights[0]['value'].get('weight_kg')} → {weights[-1]['value'].get('weight_kg')} kg ({len(weights)} readings)")
    else:
        lines.append("  Weight: not logged")
    return "\n".join(lines)


def weekly_summary_node(state: State) -> dict:
    chat_id = state["chat_id"]
    profile = state.get("profile")
    logs    = _week_logs(chat_id)
    context = _build_context(profile, logs)

    response = _llm.invoke([SystemMessage(content=_PROMPT), HumanMessage(content=context)])

    _sb.table("clients").update(
        {"last_weekly_summary_sent_at": datetime.now(timezone.utc).isoformat()}
    ).eq("chat_id", chat_id).execute()

    return {"reply": response.content, "cron_trigger": None}
