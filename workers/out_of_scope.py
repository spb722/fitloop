"""
workers/out_of_scope.py — redirect handler for off-topic messages.
"""
from __future__ import annotations

from schemas import State

_REPLY = (
    "I'm a fitness and nutrition coach, so I can only help with workouts, "
    "meal tracking, nutrition questions, and fitness goals.\n\n"
    "Got a fitness or nutrition question? I'm all yours."
)


def out_of_scope_node(state: State) -> dict:
    return {"reply": _REPLY, "stage": state.get("stage", "active")}
