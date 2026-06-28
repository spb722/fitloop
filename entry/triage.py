from __future__ import annotations

import logging

from schemas import State
from utils.logger import log_flow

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


# Parked stages → their owning worker. Meal confirmation now belongs to the
# nutrition agent (photo stage→confirm flow).
_PARKED: dict[str, str] = {
    "awaiting_meal_confirm":    "nutrition_agent",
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


def _compute_route(state: State) -> tuple[str, str]:
    """Return (destination_node, reason_for_log)."""
    cron = state.get("cron_trigger")
    if cron and cron in _CRON_ROUTES:
        return _CRON_ROUTES[cron], f"cron={cron}"

    stage = state.get("stage", "")

    if stage in _PARKED or state.get("pending"):
        if _has_red_flag(state.get("text", "")):
            logger.info("Red-flag override: interrupting parked flow, routing to red_flag")
            return "red_flag", "RED FLAG in parked flow"
        if stage in _PARKED:
            return _PARKED[stage], f"parked stage={stage}"
        pending = state.get("pending")
        worker = pending.get("worker") if isinstance(pending, dict) else None
        if worker:
            return worker, f"pending worker={worker}"
        logger.warning("parked-flow pending has no worker key; routing to out_of_scope")
        return "out_of_scope", "malformed pending (no worker key)"

    if state.get("subscription_ok") is False:
        return "payment_required", "subscription expired"

    if not state.get("profile") or stage in ("new", "onboarding"):
        return "onboarding", f"stage={stage}, no profile" if not state.get("profile") else f"stage={stage}"

    if state.get("image_b64") and not state.get("text"):
        return "nutrition_agent", "image-only → nutrition_agent direct"

    if state.get("text") or state.get("image_b64"):
        return "classifier", "active user, text/image present"

    return "echo_stub", "no input to process"


def route_after_triage(state: State) -> str:
    dest, reason = _compute_route(state)
    log_flow(state.get("run_id", "??????"), "TRIAGE", f"→ {dest}  ({reason})")
    return dest
