"""workers/checkin.py — daily proactive check-in. LLM-generated, no user message."""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
from pathlib import Path
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
import settings
from db.client import get_client
from schemas import State

_sb = get_client()
_PROMPT = (Path(__file__).parent.parent / "prompts" / "checkin.md").read_text()
_llm = ChatOpenAI(model=settings.MODEL_FAST, base_url=settings.GROQ_BASE_URL, api_key=settings.GROQ_API_KEY)


def _recent_logs(chat_id: str, days: int = 2) -> list[dict]:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    res = (
        _sb.table("progress_logs")
        .select("log_type, value, logged_at")
        .eq("chat_id", chat_id)
        .gte("logged_at", cutoff)
        .order("logged_at", desc=True)
        .execute()
    )
    return res.data or []


def _log_line(log: dict) -> str:
    v = log.get("value", {})
    t = log["log_type"]
    if t == "meal":
        foods = [f.get("name", "") for f in v.get("foods", [])]
        label = v.get("meal_label") or "meal"
        return f"{label}: {', '.join(foods)}" if foods else label
    if t == "weight":
        return f"weight: {v.get('weight_kg')} kg"
    if t == "workout":
        exs = [e.get("exercise", "") for e in v.get("exercises", [])]
        return f"workout: {', '.join(exs)}" if exs else "workout"
    return t


def checkin_node(state: State) -> dict:
    chat_id = state["chat_id"]
    profile = state.get("profile") or {}
    name    = profile.get("name", "there")
    logs    = _recent_logs(chat_id)

    if logs:
        log_lines = "\n".join(f"- {_log_line(l)}" for l in logs[:6])
        user_context = f"User: {name}\nRecent activity (last 2 days):\n{log_lines}"
    else:
        user_context = f"User: {name}\nRecent activity: none logged"

    response = _llm.invoke([SystemMessage(content=_PROMPT), HumanMessage(content=user_context)])

    _sb.table("clients").update(
        {"last_checkin_sent_at": datetime.now(timezone.utc).isoformat()}
    ).eq("chat_id", chat_id).execute()

    return {"reply": response.content, "cron_trigger": None}
