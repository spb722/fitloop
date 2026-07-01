"""
workers/memory_writer.py — extracts and stores durable user preferences.

Runs after coach/logger turns. LLM proposes typed items; code writes them to the
pgvector store via db/memory_store. Returns empty dict to preserve the preceding
worker's reply.

Key design:
- ONE item per type per user (save_memory upserts by (chat_id, mem_type)).
- LLM receives existing values so it can produce merged output.
- The LLM never writes to the store directly.
"""
from __future__ import annotations

import logging
from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

import settings
from db.client import get_client
from db.episodic_store import save_episode
from db.memory_store import list_memories, save_memory
from schemas import MemoryWriteDecision, State

logger = logging.getLogger(__name__)

# Coaching-class turns worth remembering as episodes (mirrors graph._MEMORY_INTENTS;
# restated to avoid a circular import — graph imports memory_writer_node).
_EPISODE_INTENTS = frozenset({"coaching", "progress", "checkin_reply"})

_PROMPT = (Path(__file__).parent.parent / "prompts" / "memory_writer.md").read_text()
_llm = ChatOpenAI(model=settings.MODEL_FAST, base_url=settings.GROQ_BASE_URL, api_key=settings.GROQ_API_KEY).with_structured_output(
    MemoryWriteDecision
)
_sb = get_client()


def _existing_summary(chat_id: str) -> str:
    rows = list_memories(_sb, chat_id)
    if not rows:
        return ""
    lines = [
        f"- {r['mem_type']}: {r['value']}"
        for r in rows
        if r.get("value")
    ]
    return "\n\nExisting memories for this user:\n" + "\n".join(lines)


def memory_writer_node(state: State) -> dict:
    chat_id = state["chat_id"]
    text    = (state.get("text") or "").strip()
    reply   = (state.get("reply") or "").strip()

    if not text:
        return {}

    existing_block = _existing_summary(chat_id)
    user_context   = f"User: {text}\nCoach: {reply}{existing_block}"

    try:
        decision: MemoryWriteDecision = _llm.invoke(
            [
                SystemMessage(content=_PROMPT),
                HumanMessage(content=user_context),
            ]
        )

        for item in decision.items:
            # save_memory upserts by (chat_id, mem_type) — one per type (AD-8).
            save_memory(_sb, chat_id, item.type, item.value)
        logger.debug("memory_writer: stored %d items", len(decision.items))
    except Exception as e:
        # Groq returns 400 tool_use_failed when the model emits no tool call
        # (i.e. nothing worth remembering). That's an expected no-op, not a
        # crash — log it concisely without a noisy traceback.
        logger.info("memory_writer: no memory extracted (%s)", type(e).__name__)

    # Episode save (Story 4.2) — coaching-class turns only. Own try/except so it
    # is independent of the preference block's Groq no-op and never affects the
    # reply. Heuristic summary (no LLM summarizer for MVP); key_topics deferred.
    if state.get("intent") in _EPISODE_INTENTS:
        try:
            summary = f"User: {text} Coach: {reply}".strip()[:300]
            save_episode(_sb, chat_id, summary, [])
        except Exception as exc:  # noqa: BLE001 — episode save must never affect the reply
            logger.warning("memory_writer: episode save failed (%s)", type(exc).__name__)

    return {}  # never overwrite the reply
