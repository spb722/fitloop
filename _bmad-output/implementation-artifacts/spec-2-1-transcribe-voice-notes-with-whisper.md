---
title: 'Story 2.1 — Transcribe Voice Notes with Whisper'
type: 'feature'
created: '2026-06-29'
status: 'done'
baseline_commit: '99035521db549652836c97b19ef5b9309a17bbfb'
context:
  - '{project-root}/_bmad-output/planning-artifacts/epics.md'
  - '{project-root}/_bmad-output/planning-artifacts/architecture/architecture-fitloop-2026-06-28/ARCHITECTURE-SPINE.md'
---

## Story

As a Telegram user,
I want to send a voice note and have the bot understand it,
so that I can log meals or ask the coach questions hands-free.

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** `entry/normalize_input.py` receives a voice note as `state["audio_b64"]` (base64 of the Telegram voice file, set in `channel/telegram_in.py`) but never transcribes it — it just clears `audio_b64` and passes through with empty `text`. Voice notes therefore route as empty-text messages and never reach a worker.

**Approach:** In `normalize_input_node`, when `audio_b64` is present and `text` is empty, transcribe with Groq `whisper-large-v3-turbo` via the `groq` Python client (reusing `GROQ_API_KEY` — no new key), set `state["text"]` to the transcription, and clear `audio_b64`. Transcription is an entry-node side operation: on any failure it swallows the exception, logs at `WARNING`, and falls back to `text = ""` (architecture error-handling rule) so the turn proceeds via the existing empty-text path. Downstream nodes read `state["text"]` unchanged.

## Boundaries & Constraints

**Always:**
- Transcribe only when `audio_b64` is set **and** `text` is empty (AC #1). If `text` is already populated (typed message), skip transcription and leave `text` unchanged (AC #3).
- Use Groq `whisper-large-v3-turbo` via the `groq` client, reusing `settings.GROQ_API_KEY` (FR-2.2). Model name lives in `settings.py` (`WHISPER_MODEL`), not hardcoded in the node (project convention: config in settings).
- Clear `audio_b64` (set to `None`) once handled — whether transcription succeeded, failed, or was skipped-with-text.
- Entry-node error handling (architecture): on transcription failure swallow the exception, `logger.warning(...)`, set `text = ""`, and **do not raise** (AC #4). The turn then proceeds via the existing empty-text echo/redirect path (AC #5).
- AD-2 (state mutation): return only changed keys; `normalize_input` must **not** set `reply`. Preserve the existing `messages` append (`[{"role":"user","content": user_turn}]`) using the resolved `text`.

**Ask First:**
- Any change to `channel/telegram_in.py` voice download / `audio_b64` encoding, or to `schemas.py` State fields.
- Adding a new dependency (the `groq` client is already installed — only record it in `requirements.txt`).

**Never:**
- Do not change the classifier or any worker — they consume `state["text"]` identically to typed text (AC #6).
- Do not let a transcription error propagate out of the node (no crash to the graph).
- Do not set `reply` from this node (AD-2).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Voice note | `audio_b64` set, `text` empty | transcribe → `text` = transcription; `audio_b64` = `None`; `messages` appends the transcribed user turn | — |
| Typed message | `text` set, no `audio_b64` | `text` unchanged; no transcription call | — |
| Typed + audio (rare) | `text` set **and** `audio_b64` set | keep `text`; skip transcription; `audio_b64` = `None` | — |
| Corrupt/empty audio | `audio_b64` set, transcription raises | `text` = `""`; `audio_b64` = `None`; one `WARNING` logged; node returns normally | swallow, no raise |
| Empty transcription result | API returns blank text | `text` = `""` (stripped); proceeds via empty-text path | — |
| Photo (no audio) | `image_b64` set, no `text` | unchanged behavior: `messages` appends `"[sent a photo]"` | — |

</frozen-after-approval>

## Acceptance Criteria

1. **Given** a message with `audio_b64` set and `text` empty, **when** `normalize_input` runs, **then** it transcribes via Groq `whisper-large-v3-turbo` (using `GROQ_API_KEY`), sets `state["text"]` to the transcription, and clears `audio_b64`.
2. **Given** a voice note saying "log my breakfast, two eggs and toast", **when** the turn completes, **then** the transcribed text routes through the normal pipeline and produces a logged meal entry.
3. **Given** a message with `text` already populated (typed, no audio), **when** `normalize_input` runs, **then** transcription is skipped and `text` is left unchanged.
4. **Given** a corrupt, empty, or unreadable audio payload, **when** transcription is attempted, **then** the error is swallowed, `text` is set to `""`, a `WARNING` is logged, and the node does not raise.
5. **Given** transcription failed and `text` is empty, **when** the turn proceeds, **then** it routes via the existing empty-text echo/redirect path without crashing the graph.
6. **Given** the classifier and all downstream workers, **when** they read `state["text"]`, **then** they require no code changes — they consume transcribed text identically to typed text.

## Code Map

- `entry/normalize_input.py` (UPDATE) — today: `text = state.get("text") or ""`; if `audio_b64`, set `out["audio_b64"] = None` (no transcription); appends `messages` from `text`/photo marker. This story adds the Groq transcription branch.
- `settings.py` (UPDATE) — add `WHISPER_MODEL = "whisper-large-v3-turbo"`. `GROQ_API_KEY` already present.
- `requirements.txt` (UPDATE) — add `groq` (already installed at 0.31.0; record the pin).
- `channel/telegram_in.py` (READ — do not modify) — sets `state["audio_b64"] = base64(voice bytes)` for `message.voice`. Telegram voice notes are OGG/Opus.
- `tests/test_entry_nodes.py` (UPDATE) — has `test_normalize_input_passes_text_unchanged` (text passthrough) — must keep passing.
- Classifier / workers (READ — do not modify) — consume `state["text"]` (AC #6).

## Tasks & Acceptance

**Execution:**

- [x] **`settings.py` — add `WHISPER_MODEL`.** Add `WHISPER_MODEL: str = "whisper-large-v3-turbo"` near the Groq config, so the model id is centralized (FR-2.2). (AC #1.)
- [x] **`requirements.txt` — record `groq`.** Add `groq==0.31.0` (already installed; Phase 2 dependency per architecture). No install needed.
- [x] **`entry/normalize_input.py` — Whisper transcription branch.** Add a private `_transcribe_voice(audio_b64: str) -> str` helper: base64-decode to bytes, call `groq.Groq(api_key=settings.GROQ_API_KEY).audio.transcriptions.create(model=settings.WHISPER_MODEL, file=("voice.ogg", audio_bytes))`, return `(result.text or "").strip()`. Wrap the whole body in `try/except Exception` → `logger.warning("Voice transcription failed: %s", exc)` and `return ""` (architecture entry-node rule; AC #4). In `normalize_input_node`: when `audio_b64` is set, set `text = _transcribe_voice(audio_b64)` **only if** `text` is currently empty (AC #1, #3), then set `out["text"] = text` and `out["audio_b64"] = None`. Recompute the `messages` user-turn from the resolved `text` (or photo marker). Add `import base64`, `import logging`, `from groq import Groq`, `import settings`, and a module `logger`. Do not set `reply` (AD-2). (AC #1, #3, #4, #5, #6.)
- [x] **`tests/test_entry_nodes.py` — voice transcription tests.** With `entry.normalize_input.Groq` patched (no network): (a) `audio_b64` + empty `text` → `create` called with `model=settings.WHISPER_MODEL` and a file payload; result `.text` becomes `state["text"]`; `audio_b64` is `None`; `messages` appends the transcribed turn. (b) typed `text` + no audio → `Groq` **not** called; `text` unchanged (the existing passthrough test already covers part of this — add an explicit "Groq not called" assertion). (c) transcription raises → `text == ""`, `audio_b64 is None`, no exception, WARNING logged (use `caplog`). (d) `text` present **and** `audio_b64` present → transcription skipped, `text` kept, `audio_b64` cleared.

**Acceptance Criteria (verification mapping):**
- AC #1 → test (a): transcribe + set text + clear audio.
- AC #3 → test (b)/(d): skip when text present.
- AC #4 → test (c): swallow, `text=""`, WARNING, no raise.
- AC #5 → `text=""` proceeds via the existing empty-text path (downstream unchanged; node returns normally).
- AC #6 → no worker/classifier changes; they read `state["text"]` (unchanged contract).
- AC #2 → full voice→meal pipeline requires a live Groq transcription + LLM; covered by the manual verification below (unit tests mock Groq).

## Design Notes

```python
import base64
import logging

from groq import Groq

import settings
from schemas import State

logger = logging.getLogger(__name__)


def _transcribe_voice(audio_b64: str) -> str:
    """Transcribe a base64 voice note via Groq Whisper. Entry-node rule:
    never raise — on any failure log WARNING and return "" so the turn proceeds."""
    try:
        audio_bytes = base64.b64decode(audio_b64)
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
    out: dict = {"text": text}
    if state.get("audio_b64"):
        if not text:                       # only transcribe when no typed text (AC #1/#3)
            text = _transcribe_voice(state["audio_b64"])
        out["text"] = text
        out["audio_b64"] = None            # clear once handled

    user_turn = text or ("[sent a photo]" if state.get("image_b64") else "")
    if user_turn:
        out["messages"] = [{"role": "user", "content": user_turn}]
    return out
```

Notes:
- `groq.Groq()` reads `GROQ_API_KEY` from env by default, but pass it explicitly from `settings` for consistency with `agents/common.py`.
- `file=(filename, bytes)` is the in-memory upload form (confirmed against the current `groq` client); the filename extension drives format detection — use `.ogg` for Telegram voice.
- Instantiating the client inside the helper keeps the node import-safe and makes `patch("entry.normalize_input.Groq")` trivial in tests. (A module-level singleton is unnecessary here — transcription is a low-frequency path.)
- This is a **synchronous** call inside the async graph. It is acceptable for now; FR-5.3 (typing indicator for >2s ops) is a later story and not in scope here.

## Verification

**Commands (deterministic, no network):**
- `python3 -m pytest tests/ -q` — expected: all pass, including new transcription tests + the existing passthrough test.
- `python3 -m pytest tests/test_entry_nodes.py -q` — expected: pass.
- `python3 -c "import entry.normalize_input"` — expected: imports cleanly (`groq` present).

**Manual / integration (live Groq — AC #2):**
- Send a real Telegram voice note "log my breakfast, two eggs and toast"; confirm it transcribes, routes to `meal_logger`, and logs the meal.

## Dev Agent Record

### Agent Model Used

claude-opus-4-8[1m]

### Debug Log References

- `groq` 0.31.0 was already installed (transitive) — no install performed; only recorded the pin in `requirements.txt`.
- Pre-existing `ruff` F401 warnings in `tests/test_entry_nodes.py` line 1 (`from datetime import datetime, timedelta, timezone` — all unused) were left untouched: I didn't edit that line and removing them is unrelated refactor. All code I added/edited is ruff-clean.

### Completion Notes List

- `normalize_input_node` now transcribes a voice note (`audio_b64` set, `text` empty) via Groq `whisper-large-v3-turbo`, sets `state["text"]`, and clears `audio_b64` (AC #1). The transcribed text flows into the existing `messages` append, so history is identical to a typed turn.
- `_transcribe_voice` follows the architecture entry-node rule: any failure (corrupt/empty audio, API error) is swallowed, logged at WARNING, and returns `""` — the node never raises (AC #4), so the turn proceeds via the existing empty-text path (AC #5).
- Transcription is skipped when `text` is already present; `audio_b64` is still cleared in the typed+audio edge case (AC #3).
- Model id centralized as `settings.WHISPER_MODEL` (no hardcoding). Client instantiated inside the helper for import safety and trivial test patching.
- No changes to the classifier or any worker — they read `state["text"]` unchanged (AC #6). The existing `test_normalize_input_passes_text_unchanged` still passes.
- **Review fix (empty-payload edge case):** the audio branch guard was `if state.get("audio_b64"):` (truthy), which skipped an empty-string payload (`audio_b64=""`) entirely — returning `{"text": ""}` without clearing `audio_b64`, contradicting AC #4 / the I/O matrix "Corrupt/empty audio" row. Changed to `is not None` so the field is handled whenever present, and added an empty-bytes short-circuit in `_transcribe_voice` (log WARNING + return `""` without a pointless Groq call). New regression test `test_normalize_input_handles_empty_audio_payload` locks in `{"text": "", "audio_b64": None}` + WARNING.

### Verification

- `python3 -m pytest tests/ -q` → **196 passed** (192 prior + 4 new), 0 regressions.
- `python3 -m pytest tests/test_entry_nodes.py -q` → **12 passed**.
- `python3 -c "import entry.normalize_input"` → imports cleanly (`groq` present).
- `ruff check entry/normalize_input.py settings.py` → clean. `tests/test_entry_nodes.py` → only 3 pre-existing F401 (`datetime` imports on line 1, not touched here).

### File List

- `entry/normalize_input.py` (modified) -- added `_transcribe_voice` (Groq Whisper, swallow+WARNING on failure) and the transcription branch in `normalize_input_node`; new imports (`base64`, `logging`, `groq.Groq`, `settings`) and module `logger`.
- `settings.py` (modified) -- added `WHISPER_MODEL = "whisper-large-v3-turbo"`.
- `requirements.txt` (modified) -- recorded `groq==0.31.0`.
- `tests/test_entry_nodes.py` (modified) -- added 5 voice-transcription tests (transcribe, skip-when-text, skip-when-text+audio, empty-payload, swallow-error).

## Change Log

- 2026-06-29 -- Story 2.1 implemented (Epic 2 begins): `normalize_input` transcribes voice notes via Groq `whisper-large-v3-turbo` when `audio_b64` is set and `text` is empty; failures swallow to `text=""` with a WARNING (no raise). Added `WHISPER_MODEL` to settings, recorded `groq` in requirements.txt. 4 tests added, full suite green (196 passed).

## Status

done
