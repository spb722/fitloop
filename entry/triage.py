from __future__ import annotations

import logging

from schemas import State

logger = logging.getLogger(__name__)

_RED_FLAG_PHRASES = frozenset([
    'chest pain', 'heart attack', 'cardiac',
    "can't breathe", 'cant breathe', 'shortness of breath',
    'faint', 'fainting', 'fainted', 'dizzy', 'dizziness',
    'palpitation', 'palpitations',
    'self harm', 'self-harm', 'suicid', 'kill myself',
    'eating disorder', 'purging', 'laxative', 'starving myself',
])


def _has_red_flag(text: str) -> bool:
    t = (text or '').lower()
    return any(phrase in t for phrase in _RED_FLAG_PHRASES)


# Parked stages → their owning worker
_PARKED: dict[str, str] = {
    "awaiting_meal_confirm":    "meal_logger",
    "awaiting_weight_confirm":  "weight_logger",
    "awaiting_workout_confirm": "workout_logger",
}

# Cron triggers → their worker
_CRON_ROUTES: dict[str, str] = {
    "checkin":          "checkin",
    "weekly_summary":   "weekly_summary",
    "re_engagement":    "re_engagement",
}


def triage_node(state: State) -> dict:
    return {}


def route_after_triage(state: State) -> str:
    # Gate 0: cron-triggered proactive message — bypasses all user gates
    cron = state.get("cron_trigger")
    if cron and cron in _CRON_ROUTES:
        return _CRON_ROUTES[cron]

    stage = state.get("stage", "")

    # Gate 1: resume a parked clarify flow
    if stage in _PARKED or state.get("pending"):
        if _has_red_flag(state.get("text", "")):
            logger.info("Red-flag override: interrupting parked flow, routing to red_flag")
            return "red_flag"
        if stage in _PARKED:
            return _PARKED[stage]
        pending = state.get("pending")
        worker = pending.get("worker") if isinstance(pending, dict) else None
        if worker:
            return worker
        logger.warning("parked-flow pending has no worker key; routing to out_of_scope")
        return "out_of_scope"

    # Gate 2: subscription expired
    if state.get("subscription_ok") is False:
        return "payment_required"

    # Gate 3: new user or mid-onboarding
    if not state.get("profile") or stage in ("new", "onboarding"):
        return "onboarding"

    # Gate 4: image-only → meal_logger directly (no classifier needed)
    if state.get("image_b64") and not state.get("text"):
        return "meal_logger"

    # Gate 5: active free-form text (and/or image+text) → classifier
    if state.get("text") or state.get("image_b64"):
        return "classifier"

    return "echo_stub"
