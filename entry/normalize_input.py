from __future__ import annotations

from schemas import State


def normalize_input_node(state: State) -> dict:
    if state.get("audio_b64"):
        # M1: transcribe via Gemini; for now clear audio and pass through
        return {"audio_b64": None, "text": state.get("text") or ""}
    return {"text": state.get("text") or ""}
