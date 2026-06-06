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

logger = logging.getLogger(__name__)

_PROMPT = (Path(__file__).parent.parent / "prompts" / "classifier.md").read_text()
_llm = ChatOpenAI(model=settings.MODEL_FAST, base_url=settings.GROQ_BASE_URL, api_key=settings.GROQ_API_KEY).with_structured_output(
    IntentClassification
)

_INTENT_ROUTES: dict[str, str] = {
    "log_meal":      "meal_logger",
    "log_weight":    "weight_logger",
    "log_workout":   "workout_logger",
    "coaching":      "coach",
    "plan_change":   "coach",
    "progress":      "coach",
    "checkin_reply": "coach",
    "red_flag":      "red_flag",
    "out_of_scope":  "out_of_scope",
}


def classifier_node(state: State) -> dict:
    text = state.get("text") or "(image only)"
    content: list = [{"type": "text", "text": text}]
    if state.get("image_b64"):
        content.append({"type": "image_url", "image_url": f"data:image/jpeg;base64,{state['image_b64']}"})
    try:
        result: IntentClassification = _llm.invoke([SystemMessage(content=_PROMPT), HumanMessage(content=content)])
        logger.info("Classified intent=%s", result.intent)
        return {"intent": result.intent}
    except Exception as e:
        logger.error("Classifier LLM error: %s", e, exc_info=True)
        return {"intent": "out_of_scope"}


def route_after_classifier(state: State) -> str:
    intent = state.get("intent") or "out_of_scope"
    return _INTENT_ROUTES.get(intent, "out_of_scope")
