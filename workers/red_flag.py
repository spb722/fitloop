"""
workers/red_flag.py — safety handler for Tier-2 red flags.

Never coaches through acute danger. Expresses care, directs to professionals.
"""
from __future__ import annotations

from schemas import State
from utils.logger import log_flow

_REPLY = (
    "I'm concerned about what you've shared. Please don't push through this — "
    "reach out to a doctor or healthcare professional right away.\n\n"
    "If this is an emergency, contact your local emergency services immediately.\n\n"
    "I'm here for fitness and nutrition support once you're safe and well."
)


def red_flag_node(state: State) -> dict:
    log_flow(state.get("run_id", "??????"), "RED_FLAG", "safety response sent")
    return {"reply": _REPLY, "stage": state.get("stage", "active")}
