"""
entry/classifier.py — intent classifier node and post-classifier routing function.
"""
from __future__ import annotations

import logging
from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

import settings
from schemas import IntentClassification, State
from utils.logger import log_flow

logger = logging.getLogger(__name__)

_PROMPT = (Path(__file__).parent.parent / "prompts" / "classifier.md").read_text()
_llm = ChatOpenAI(model=settings.MODEL_FAST, base_url=settings.GROQ_BASE_URL, api_key=settings.GROQ_API_KEY).with_structured_output(
    IntentClassification
)

# Intents route to one of two tool-calling agents (nutrition / training), or to
# the unchanged simple workers. The agents reason about the message and pick
# their own tools — so "what's my workout today?" (plan_change) lands in the
# training agent, which READS the plan instead of re-creating it.
_INTENT_ROUTES: dict[str, str] = {
    "log_meal":      "nutrition_agent",
    "log_weight":    "weight_logger",
    "log_workout":   "training_agent",
    "coaching":      "coach",
    "plan_change":   "training_agent",
    "progress":      "coach",
    "checkin_reply": "coach",
    "red_flag":      "red_flag",
    "out_of_scope":  "out_of_scope",
}


def classifier_node(state: State) -> dict:
    text = state.get("text") or "(image only)"
    content: list = [{"type": "text", "text": text}]
    if state.get("image_b64"):
        content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{state['image_b64']}"}})
    run_id = state.get("run_id", "??????")
    try:
        result: IntentClassification = _llm.invoke([SystemMessage(content=_PROMPT), HumanMessage(content=content)])
        logger.info("Classified intent=%s", result.intent)
        log_flow(run_id, "CLASSIFY", f"intent={result.intent}")
        return {"intent": result.intent}
    except Exception as e:
        logger.error("Classifier LLM error: %s", e, exc_info=True)
        log_flow(run_id, "CLASSIFY", "intent=out_of_scope  (LLM error fallback)")
        return {"intent": "out_of_scope"}


def route_after_classifier(state: State) -> str:
    intent = state.get("intent") or "out_of_scope"
    return _INTENT_ROUTES.get(intent, "out_of_scope")
