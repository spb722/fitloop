from __future__ import annotations

from schemas import State


def normalize_input_node(state: State) -> dict:
    text = state.get("text") or ""
    out: dict = {"text": text}
    if state.get("audio_b64"):
        # M1: transcribe via Gemini; for now clear audio and pass through
        out["audio_b64"] = None

    # Record the incoming user turn so the coach and agents have conversation
    # history (messages uses an additive reducer, so this appends).
    user_turn = text or ("[sent a photo]" if state.get("image_b64") else "")
    if user_turn:
        out["messages"] = [{"role": "user", "content": user_turn}]
    return out
