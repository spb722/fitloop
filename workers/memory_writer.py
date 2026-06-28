"""
workers/memory_writer.py — extracts and stores durable user preferences.

Runs after coach turns. LLM proposes typed items; code writes to the LangGraph
store. Returns empty dict to preserve the preceding worker's reply.

Key design:
- ONE item per type per user (type used as the store key — overwrite = update).
- LLM receives existing values so it can produce merged output.
- Gemini never writes to the store directly.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from langgraph.store.base import BaseStore

import settings
from schemas import MemoryWriteDecision, State

_PROMPT = (Path(__file__).parent.parent / "prompts" / "memory_writer.md").read_text()
_llm = ChatOpenAI(model=settings.MODEL_FAST, base_url=settings.GROQ_BASE_URL, api_key=settings.GROQ_API_KEY).with_structured_output(
    MemoryWriteDecision
)


def _existing_summary(store: BaseStore, chat_id: str) -> str:
    items = store.search((chat_id, "memories"))
    if not items:
        return ""
    lines = [
        f"- {item.value.get('type')}: {item.value.get('value')}"
        for item in items
        if item.value
    ]
    return "\n\nExisting memories for this user:\n" + "\n".join(lines)


def memory_writer_node(state: State, *, store: BaseStore) -> dict:
    chat_id = state["chat_id"]
    text    = (state.get("text") or "").strip()
    reply   = (state.get("reply") or "").strip()

    if not text:
        return {}

    existing_block = _existing_summary(store, chat_id)
    user_context   = f"User: {text}\nCoach: {reply}{existing_block}"

    try:
        decision: MemoryWriteDecision = _llm.invoke(
            [
                SystemMessage(content=_PROMPT),
                HumanMessage(content=user_context),
            ]
        )

        now = datetime.now(timezone.utc).isoformat()
        for item in decision.items:
            store.put(
                (chat_id, "memories"),
                item.type,  # type as key — one per type, overwrites previous
                {"type": item.type, "value": item.value, "updated_at": now},
            )
        logger.debug("memory_writer: stored %d items", len(decision.items))
    except Exception as e:
        # Groq returns 400 tool_use_failed when the model emits no tool call
        # (i.e. nothing worth remembering). That's an expected no-op, not a
        # crash — log it concisely without a noisy traceback.
        logger.info("memory_writer: no memory extracted (%s)", type(e).__name__)

    return {}  # never overwrite the reply
