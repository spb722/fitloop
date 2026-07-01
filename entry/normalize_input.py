from __future__ import annotations

import base64
import logging

from groq import Groq

import settings
from schemas import State

logger = logging.getLogger(__name__)


def _transcribe_voice(audio_b64: str) -> str:
    """Transcribe a base64 voice note via Groq Whisper.

    Entry-node rule: never raise. On any failure (corrupt/empty/unreadable audio,
    API error) log at WARNING and return "" so the turn proceeds via the existing
    empty-text path.
    """
    try:
        audio_bytes = base64.b64decode(audio_b64)
        if not audio_bytes:
            logger.warning("Voice transcription skipped: empty audio payload")
            return ""
        client = Groq(api_key=settings.GROQ_API_KEY)
        result = client.audio.transcriptions.create(
            model=settings.WHISPER_MODEL,
            file=("voice.ogg", audio_bytes),  # Telegram voice = OGG/Opus; name drives format
        )
        return (result.text or "").strip()
    except Exception as exc:  # noqa: BLE001 — entry node must not raise
        logger.warning("Voice transcription failed: %s", exc)
        return ""


def normalize_input_node(state: State) -> dict:
    text = state.get("text") or ""
    # Intent is per-turn: clear any stale value the checkpointer persisted from a
    # previous turn so classifier-bypassing turns (parked confirms, image-only,
    # cron) don't inherit an old intent (would misroute memory consolidation).
    # The classifier sets it fresh later when it runs.
    out: dict = {"text": text, "intent": None}
    if state.get("audio_b64") is not None:
        # Handle the audio field whenever it's present — even an empty/corrupt
        # payload must be routed through the helper (which fails safely) and the
        # field cleared. A truthy check would skip "" and leave audio_b64 set.
        # Transcribe only when there's no typed text (a voice note). If text is
        # already present, keep it and just clear the audio payload.
        if not text:
            text = _transcribe_voice(state["audio_b64"])
        out["text"] = text
        out["audio_b64"] = None

    # Record the incoming user turn so the coach and agents have conversation
    # history (messages uses an additive reducer, so this appends).
    user_turn = text or ("[sent a photo]" if state.get("image_b64") else "")
    if user_turn:
        out["messages"] = [{"role": "user", "content": user_turn}]
    return out
