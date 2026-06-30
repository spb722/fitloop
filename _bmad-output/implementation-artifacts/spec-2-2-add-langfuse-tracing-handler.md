---
title: 'Story 2.2 — Add LangFuse Tracing Handler'
type: 'feature'
created: '2026-06-29'
status: 'done'
baseline_commit: '99035521db549652836c97b19ef5b9309a17bbfb'
context:
  - '{project-root}/_bmad-output/planning-artifacts/epics.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-2-1-transcribe-voice-notes-with-whisper.md'
  - '{project-root}/_bmad-output/planning-artifacts/architecture/architecture-fitloop-2026-06-28/ARCHITECTURE-SPINE.md'
---

## Story

As an operator of FitAgent,
I want a tracing handler factory that activates only when LangFuse keys are present,
so that I can observe runs in production without adding any risk or latency when tracing is off.

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** FitAgent has no run observability. We want LangFuse tracing that is a **strict no-op** when keys are absent (AD-10) — zero latency, zero risk to the user reply path — and that activates automatically when keys are present.

**Approach:** Add LangFuse config to `settings.py` (`LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST`, `ENABLE_TRACING = bool(LANGFUSE_PUBLIC_KEY)`). Add `utils/tracing.py` with `make_langfuse_handler(chat_id, run_id)` returning a `CallbackHandler` (from `langfuse.langchain`) or `None` when tracing is disabled. Document the new env vars in `.env.example`. No tracing code path may raise into the reply path. **Attaching** the handler to the bot/cron invocations is Story 2.3.

**Library-version note (resolved decision):** LangFuse must be **v3+** (the `langfuse.langchain` import path; v2 used `langfuse.callback`). In v3+, `CallbackHandler()` takes **no** `session_id`/`user_id`/`tags` constructor args — trace attributes are attached at invoke time via the run config's `metadata` keys `langfuse_session_id`, `langfuse_user_id`, `langfuse_tags`. To honor the AC's intent under v3, this story ships the AC-named `make_langfuse_handler(chat_id, run_id)` (returns the handler or `None`) **plus** a companion `langfuse_config(chat_id, run_id)` that bundles the handler with that trace metadata, so Story 2.3 merges it into the graph config. Pin **`langfuse==3.15.0`** (latest v3; smaller jump from the installed 2.44 and lower conflict risk with the langchain/langgraph 1.0-alpha stack than v4).

## Boundaries & Constraints

**Always:**
- AD-10 strict no-op: when `LANGFUSE_PUBLIC_KEY` is unset, `make_langfuse_handler` returns `None` and `langfuse_config` returns `{}` — **no** network or init work, no import cost paid lazily inside the disabled branch.
- No tracing code path may raise into the reply path: wrap handler construction in `try/except` → log WARNING, return `None`/`{}`.
- Trace attribution intent (AC): `session_id = chat_id`, `user_id = chat_id`, `run_id` as a tag — conveyed via the v3 metadata mechanism (`langfuse_session_id`, `langfuse_user_id`, `langfuse_tags`) in `langfuse_config`.
- Secrets via env only (NFR-5): new keys in `settings.py` from env + documented in `.env.example`. Never hardcode.
- `LANGFUSE_HOST` defaults to `https://cloud.langfuse.com`.

**Ask First:**
- Attaching tracing to `telegram_in.py` / `cron/scheduler.py` — that is Story 2.3 (FR-3.3). Keep this story to settings + the factory module + `.env.example`.

**Never:**
- Do not import `langfuse` at module top level in a way that makes the disabled path do work — import `CallbackHandler` lazily inside the enabled branch so a missing/broken langfuse never affects the no-trace path.
- Do not pin a langfuse v2 (no `langfuse.langchain`) or default to v4 (heavier OTel rewrite; higher alpha-stack conflict risk).
- Do not let tracing add latency to the synchronous reply.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Tracing off | `LANGFUSE_PUBLIC_KEY` unset → `ENABLE_TRACING=False` | `make_langfuse_handler(...)` → `None`; `langfuse_config(...)` → `{}`; no langfuse import/init | — |
| Tracing on | `LANGFUSE_PUBLIC_KEY` set | `make_langfuse_handler(...)` → a `langfuse.langchain.CallbackHandler`; `langfuse_config(...)` → `{"callbacks": [handler], "metadata": {langfuse_session_id, langfuse_user_id, langfuse_tags}}` | — |
| Handler init fails | keys set but langfuse import/construct raises | `make_langfuse_handler` logs WARNING, returns `None`; `langfuse_config` returns `{}` | swallow, never raise |
| settings load | module import | `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST` (default cloud), `ENABLE_TRACING=bool(public_key)` all present | — |
| .env.example | reviewed | documents `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST` | — |

</frozen-after-approval>

## Acceptance Criteria

1. **Given** the settings module, **when** it loads, **then** `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST` (default `https://cloud.langfuse.com`), and `ENABLE_TRACING = bool(LANGFUSE_PUBLIC_KEY)` are all available.
2. **Given** `LANGFUSE_PUBLIC_KEY` is set, **when** `make_langfuse_handler(chat_id, run_id)` is called, **then** it returns a `CallbackHandler` (from `langfuse.langchain`); and `langfuse_config(chat_id, run_id)` carries `session_id=chat_id`, `user_id=chat_id`, and `run_id` as a tag (via v3 `metadata` keys). *(v3 adaptation of the AC's "handler with session_id/user_id/tag" — see Intent note.)*
3. **Given** `LANGFUSE_PUBLIC_KEY` is unset, **when** `make_langfuse_handler(...)` is called, **then** it returns `None` and performs no network or initialization work.
4. **Given** the tracing module is imported and used, **when** any tracing call runs, **then** no tracing code path can raise an exception that surfaces to the user reply path.
5. **Given** the `.env.example` file, **when** it is reviewed after this story, **then** it documents `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, and `LANGFUSE_HOST`.

## Code Map

- `settings.py` (UPDATE) — add the four LangFuse settings. Pattern: `os.getenv` like `GROQ_API_KEY`.
- `utils/tracing.py` (NEW) — `make_langfuse_handler(chat_id, run_id)` + `langfuse_config(chat_id, run_id)`; AD-10 no-op + exception-safe. Sits beside `utils/logger.py`, `utils/history.py`.
- `.env.example` (UPDATE) — add a LangFuse block.
- `requirements.txt` (UPDATE) — bump `langfuse` to `3.15.0` (currently 2.44.0 installed; v2 lacks `langfuse.langchain`).
- `channel/telegram_in.py`, `cron/scheduler.py` (DO NOT TOUCH) — Story 2.3 wires the handler in.

## Tasks & Acceptance

**Execution:**

- [x] **Dependency — upgrade langfuse to v3.** `pip install "langfuse==3.15.0"`. Verify `from langfuse.langchain import CallbackHandler` imports and the full test suite stays green (alpha-stack conflict check, like the checkpointer). If 3.15.0 conflicts, pin the newest v3 that resolves cleanly and note it. Update `requirements.txt` to the resolved pin.
- [x] **`settings.py` — LangFuse config.** Add `LANGFUSE_PUBLIC_KEY = os.getenv("LANGFUSE_PUBLIC_KEY", "")`, `LANGFUSE_SECRET_KEY = os.getenv("LANGFUSE_SECRET_KEY", "")`, `LANGFUSE_HOST = os.getenv("LANGFUSE_HOST", "https://cloud.langfuse.com")`, `ENABLE_TRACING = bool(LANGFUSE_PUBLIC_KEY)`. (AC #1.)
- [x] **`utils/tracing.py` (new) — factory + config.** `make_langfuse_handler(chat_id: str, run_id: str)`: return `None` if not `settings.ENABLE_TRACING` (no import/work — AC #3); else, inside `try/except Exception` (log WARNING, return `None` — AC #4), lazily `from langfuse.langchain import CallbackHandler` and return `CallbackHandler()`. `langfuse_config(chat_id: str, run_id: str) -> dict`: build the handler via `make_langfuse_handler`; return `{}` if `None`; else `{"callbacks": [handler], "metadata": {"langfuse_session_id": chat_id, "langfuse_user_id": chat_id, "langfuse_tags": [run_id]}}`. Module `logger`. (AC #2, #3, #4.)
- [x] **`.env.example` — document keys.** Add a LangFuse block: `LANGFUSE_PUBLIC_KEY=`, `LANGFUSE_SECRET_KEY=`, `LANGFUSE_HOST=https://cloud.langfuse.com`. (AC #5.)
- [x] **`tests/test_tracing.py` (new).** (a) tracing off (`ENABLE_TRACING=False`) → `make_langfuse_handler("c","r")` is `None` and `langfuse_config("c","r") == {}` (patch `settings.ENABLE_TRACING`/`LANGFUSE_PUBLIC_KEY`). (b) tracing on → patch `langfuse.langchain.CallbackHandler` with a stub; `make_langfuse_handler` returns the stub instance; `langfuse_config` returns the handler in `callbacks` and `metadata` with `langfuse_session_id=chat_id`, `langfuse_user_id=chat_id`, `langfuse_tags=[run_id]`. (c) handler construction raises → `make_langfuse_handler` returns `None`, `langfuse_config` returns `{}`, WARNING logged, no exception. (d) settings expose all four names with correct default host.

**Acceptance Criteria (verification mapping):**
- AC #1 → test (d) + settings import.
- AC #2 → test (b): handler type + metadata carries session/user/tag.
- AC #3 → test (a): None + `{}`, no work.
- AC #4 → test (c): swallow + WARNING.
- AC #5 → `.env.example` documents the three keys (grep in verification).

## Design Notes

```python
# utils/tracing.py
from __future__ import annotations
import logging
import settings

logger = logging.getLogger(__name__)


def make_langfuse_handler(chat_id: str, run_id: str):
    """Return a LangFuse LangChain CallbackHandler, or None when tracing is off.
    Strict no-op + exception-safe (AD-10): never raises into the reply path."""
    if not settings.ENABLE_TRACING:
        return None
    try:
        from langfuse.langchain import CallbackHandler  # lazy: only when enabled
        return CallbackHandler()
    except Exception as exc:  # noqa: BLE001 — tracing must never break the reply path
        logger.warning("LangFuse handler init failed: %s", exc)
        return None


def langfuse_config(chat_id: str, run_id: str) -> dict:
    """Config fragment to merge into graph.ainvoke(config=...). {} when tracing off.
    v3 attaches trace attributes via metadata, not the handler constructor."""
    handler = make_langfuse_handler(chat_id, run_id)
    if handler is None:
        return {}
    return {
        "callbacks": [handler],
        "metadata": {
            "langfuse_session_id": chat_id,
            "langfuse_user_id": chat_id,
            "langfuse_tags": [run_id],
        },
    }
```

Notes:
- The `chat_id`/`run_id` params on `make_langfuse_handler` are kept (AC-named signature) though the v3 handler itself is parameterless; the attribution lives in `langfuse_config`. Story 2.3 calls `langfuse_config(chat_id, run_id)` and merges it into the existing config (which already carries `configurable.thread_id`).
- Lazy import inside the enabled branch guarantees the disabled path does zero langfuse work (AC #3) and that a broken/missing langfuse never affects no-trace runs.
- `ENABLE_TRACING = bool(LANGFUSE_PUBLIC_KEY)` keys activation off the public key alone, per the AC.

## Verification

**Commands (deterministic, no network):**
- `python3 -m pytest tests/ -q` — expected: all pass incl. new `tests/test_tracing.py`.
- `python3 -c "import utils.tracing"` — imports cleanly.
- `python3 -c "from langfuse.langchain import CallbackHandler; print('v3 ok')"` — v3 import path present.
- `grep -E "LANGFUSE_(PUBLIC|SECRET)_KEY|LANGFUSE_HOST" .env.example` — three keys documented.

**Manual / integration (live LangFuse — optional):**
- With real `LANGFUSE_*` keys set, a traced run appears in the LangFuse dashboard with `session_id`/`user_id` = chat_id and the run_id tag. (Full wiring is Story 2.3.)

## Dev Agent Record

### Agent Model Used

claude-opus-4-8[1m]

### Debug Log References

- Upgraded `langfuse` 2.44.0 → **3.15.0** (latest v3). `from langfuse.langchain import CallbackHandler` now resolves (v2 lacked it). Full suite stayed green (204 passed), so no alpha-stack conflict — unlike the checkpointer incident. pip printed conflict warnings only for **unrelated** global packages (resume-matcher, embedchain, deepeval, etc.), none touching the langchain/langgraph/langfuse stack.
- Decision recorded with the user: Option A (factory returns a bare handler; trace attributes attached via metadata in a companion `langfuse_config`) + pin v3 over v4.

### Completion Notes List

- `settings.py`: added `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST` (default `https://cloud.langfuse.com`), `ENABLE_TRACING = bool(LANGFUSE_PUBLIC_KEY)` (AC #1).
- `utils/tracing.py`: `make_langfuse_handler(chat_id, run_id)` returns `None` when tracing is off (no import/work — AC #3) or on construction error (swallow + WARNING — AC #4); otherwise lazily imports `langfuse.langchain.CallbackHandler` and returns `CallbackHandler()` (AC #2). `langfuse_config(chat_id, run_id)` returns `{}` when off, else `{"callbacks": [handler], "metadata": {langfuse_session_id, langfuse_user_id, langfuse_tags}}` — the v3 way to convey the AC's session_id/user_id/run-id-tag intent.
- `.env.example`: documented the three LangFuse keys (AC #5).
- AD-10 honored: lazy import inside the enabled branch means the disabled path does zero langfuse work; nothing in the tracing path can raise into the reply.
- Story 2.3 will call `langfuse_config(chat_id, run_id)` and merge it into the bot/cron `graph.ainvoke(config=...)`. No bot/cron files touched here.

### Verification

- `python3 -m pytest tests/ -q` → **204 passed** (197 prior + 7 new), 0 regressions.
- `python3 -m pytest tests/test_tracing.py -q` → **7 passed**.
- `python3 -c "from langfuse.langchain import CallbackHandler"` → v3 import path present.
- `python3 -c "import utils.tracing"` → clean.
- `grep -E "LANGFUSE_(PUBLIC|SECRET)_KEY|LANGFUSE_HOST" .env.example` → three keys documented.
- `ruff check utils/tracing.py settings.py tests/test_tracing.py` → All checks passed.

### File List

- `utils/tracing.py` (new) -- `make_langfuse_handler` + `langfuse_config`; AD-10 strict no-op + exception-safe.
- `settings.py` (modified) -- added the four LangFuse settings.
- `.env.example` (modified) -- added the LangFuse key block.
- `requirements.txt` (modified) -- pinned `langfuse==3.15.0` (v3).
- `tests/test_tracing.py` (new) -- 7 tests: settings exposure, off→None/{}, on→handler+metadata, exception safety.

## Change Log

- 2026-06-29 -- Story 2.2 implemented: LangFuse tracing handler factory (`utils/tracing.py`) — strict no-op when keys absent (AD-10), exception-safe; settings + `.env.example` updated; langfuse upgraded to v3.15.0. v3 trace attributes (session/user/tags) conveyed via `langfuse_config` metadata. 7 tests added, full suite green (204 passed).

## Status

done
