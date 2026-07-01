"""
workers/coach.py — ungrounded coaching worker (MVP).

Uses SOUL + guardrails + coach prompt + user profile + learned memories.
No RAG, no retriever. Gemini generates a free-text coaching response.
Tier-2 red flags must be caught by the classifier before reaching this node.
"""
from __future__ import annotations

import logging
from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

import settings
from db.client import get_client
from db.episodic_store import retrieve_relevant_episodes
from db.memory_store import retrieve_relevant_memories
from schemas import State
from utils.history import recent_lc_history
from utils.logger import log_flow

logger = logging.getLogger(__name__)

_PROMPTS_DIR = Path(__file__).parent.parent / "prompts"
_SOUL       = (_PROMPTS_DIR / "SOUL.md").read_text()
_GUARDRAILS = (_PROMPTS_DIR / "guardrails.md").read_text()
_COACH      = (_PROMPTS_DIR / "coach.md").read_text()

_llm = ChatOpenAI(model=settings.MODEL_STRONG, base_url=settings.GROQ_BASE_URL, api_key=settings.GROQ_API_KEY)
_sb  = get_client()


def _build_system(profile: dict | None, memories: list[dict] | None = None,
                  episodes: list[dict] | None = None) -> str:
    profile_block = ""
    if profile:
        name     = profile.get("name", "the user")
        age      = profile.get("age", "unknown")
        sex      = profile.get("sex", "unknown")
        weight   = profile.get("weight_kg", "unknown")
        height   = profile.get("height_cm", "unknown")
        goal     = profile.get("goal", "unknown")
        level    = profile.get("training_level", "unknown")
        days     = profile.get("training_days", "unknown")
        equip    = profile.get("equipment", "unknown")
        diet     = profile.get("dietary_pref", "unknown")
        cal_tgt  = profile.get("target_calories", "unknown")
        prot_tgt = profile.get("target_protein_g", "unknown")
        profile_block = (
            f"\n\n## User profile\n"
            f"Name: {name} | Age: {age} | Sex: {sex} | "
            f"Weight: {weight} kg | Height: {height} cm\n"
            f"Goal: {goal} | Level: {level} | Training days/week: {days}\n"
            f"Equipment: {equip} | Diet: {diet}\n"
            f"Daily targets: {cal_tgt} kcal, {prot_tgt}g protein"
        )

    memory_block = ""
    if memories:
        lines = [
            f"- {m.get('mem_type', '?')}: {m.get('value', '')}"
            for m in memories
            if m.get("value")
        ]
        if lines:
            memory_block = "\n\n## Learned preferences\n" + "\n".join(lines)

    episode_block = ""
    if episodes:
        lines = [f"- {e.get('summary', '')}" for e in episodes if e.get("summary")]
        if lines:
            episode_block = "\n\n## Relevant past events\n" + "\n".join(lines)

    return f"{_SOUL}\n\n{_GUARDRAILS}\n\n{_COACH}{profile_block}{memory_block}{episode_block}"


def coach_node(state: State) -> dict:
    question  = state.get("text") or ""
    profile   = state.get("profile")

    # Retrieve only the top-k semantically relevant preferences (NFR-3 hot-path
    # bound). Never let a retrieval failure break the reply (store/Ollama outage).
    memories: list[dict] = []
    episodes: list[dict] = []
    if question:
        try:
            memories = retrieve_relevant_memories(_sb, state["chat_id"], question, top_k=5)
        except Exception as exc:  # noqa: BLE001 — hot path must stay resilient
            logger.warning("memory retrieval failed: %s", exc)
        try:
            episodes = retrieve_relevant_episodes(_sb, state["chat_id"], question, top_k=3)
        except Exception as exc:  # noqa: BLE001 — hot path must stay resilient
            logger.warning("episode retrieval failed: %s", exc)

    # Recent conversation so follow-ups ("advantage of THIS workout?") resolve.
    # exclude_last drops the current user turn (normalize_input already appended
    # it) — we add it back explicitly below.
    history = recent_lc_history(state.get("messages"), exclude_last=True)

    response = _llm.invoke(
        [
            SystemMessage(content=_build_system(profile, memories, episodes)),
            *history,
            HumanMessage(content=question),
        ]
    )

    log_flow(state.get("run_id", "??????"), "COACH", f"coaching reply {len(response.content)} chars  memories={len(memories)} episodes={len(episodes)} history={len(history)}")
    return {
        "reply": response.content,
        "stage": state.get("stage", "active"),
        "messages": [{"role": "assistant", "content": response.content}],
    }
