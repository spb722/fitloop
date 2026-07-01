---
title: 'Story 4.2 — Save Episodes After Coaching Turns'
type: 'feature'
created: '2026-07-01'
status: 'done'
baseline_commit: 'b36444c'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/spec-4-1-create-episodic-memory-table-and-store.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-3-5-expand-memory-consolidation-routing.md'
  - '{project-root}/_bmad-output/planning-artifacts/architecture/architecture-fitloop-2026-06-28/ARCHITECTURE-SPINE.md'
---

## Story

As a FitAgent user,
I want my meaningful coaching interactions remembered as events,
so that the coach can build a history of what we've actually discussed.

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Story 4.1 built the `episodic_memory` table + store, but nothing writes to it. Coaching-class turns should be summarized into episodes so the coach (Story 4.3) can recall past events.

**Approach:** In `workers/memory_writer.py` (the only node that may write memory, AD-9), after the existing preference-extraction step, also `save_episode(...)` when `state["intent"]` ∈ {`coaching`, `progress`, `checkin_reply`}. The summary is a heuristic — truncate/join the user message + coach reply to ≤300 chars (no dedicated LLM summarizer for MVP); `key_topics=[]` for now. The episode save gets its **own** try/except (swallow + WARNING) so it's independent of the preference block's Groq no-op and never affects the reply. `memory_writer` still returns `{}` (AD-2). Non-coaching turns save no episode.

## Boundaries & Constraints

**Always:**
- Only `memory_writer` writes episodes (AD-9); it runs post-reply (final node). No other worker calls `save_episode`.
- Gate episode save on `state.get("intent")` ∈ {`coaching`, `progress`, `checkin_reply`} — the same coaching-class set as memory routing. (Intent is per-turn thanks to the Story 3.5 reset, so it reflects the current turn.)
- Summary heuristic: join user text + coach reply, truncate to ≤300 chars. No LLM summarizer call.
- Episode save is wrapped in its **own** `try/except` → log WARNING, swallow. Must not affect `reply` and must not be skipped by the preference block's exception handling (AC: save failure logged + swallowed).
- `memory_writer_node` still returns `{}` (AD-2 / FR-6.3) — never sets/overwrites `reply`.
- Reuse `db.episodic_store.save_episode` (Story 4.1); do not touch `graph.py` routing (memory_writer already runs on coaching turns via Story 3.5).

**Ask First:**
- Adding an LLM summarizer or key-topic extraction (out of MVP scope — FR-7.3 is heuristic-only).
- Changing which intents count as coaching-class.

**Never:**
- Do not save an episode on non-coaching turns (e.g. one-off logs) — gate strictly on intent.
- Do not call `save_episode` from any worker other than `memory_writer` (AD-9).
- Do not let an episode-save failure raise into the turn / affect the reply.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Behavior |
|----------|--------------|----------|
| Coaching turn | `intent ∈ {coaching, progress, checkin_reply}`, text + reply set | `save_episode(_sb, chat_id, summary, [])`; summary = joined user+coach, ≤300 chars |
| Non-coaching | `intent ∈ {log_meal, ...}` or None | no `save_episode` call |
| Keyword logger turn | logger turn with pref keyword (intent `log_*`) | preference save may run; **no** episode (intent not coaching-class) |
| Long turn | user+coach text > 300 chars | summary truncated to ≤300 |
| Save fails | `save_episode` raises (embed/DB error) | WARNING logged, swallowed; `reply` unaffected; returns `{}` |
| Return contract | any | `memory_writer_node` returns `{}` |

## Acceptance Criteria

1. **Given** a turn whose `intent` ∈ {`coaching`, `progress`, `checkin_reply`}, **when** `memory_writer` runs after the reply, **then** it calls `save_episode(...)` to store an episode for that turn.
2. **Given** a coaching turn, **when** the episode summary is generated, **then** it truncates/joins the user message and coach reply to ≤300 characters (no dedicated LLM summarizer for MVP).
3. **Given** `memory_writer` is the node performing the save, **when** an episode is written, **then** no worker calls `save_episode(...)` directly — only `memory_writer` writes to `episodic_memory` (AD-9), post-reply.
4. **Given** a non-coaching turn (e.g. a one-off meal log), **when** it completes, **then** no episode is saved.
5. **Given** `memory_writer` saves an episode, **when** it returns, **then** it still returns `{}` and does not overwrite the prior worker's `reply` (AD-2).
6. **Given** the episode save fails (e.g. embedding endpoint error), **when** `memory_writer` runs, **then** the error is logged and swallowed — the user's reply is unaffected.

## Code Map

- `workers/memory_writer.py` (UPDATE) — import `save_episode`; add `_EPISODE_INTENTS` set; after the preference block, gated episode save in its own try/except.
- `db/episodic_store.py` (READ — Story 4.1) — `save_episode(sb, chat_id, summary, key_topics)`.
- `graph.py` (READ — no change) — `_should_run_memory_writer` already routes coaching turns to `memory_writer` (Story 3.5).
- `entry/normalize_input.py` (READ) — resets `intent` per turn (Story 3.5), so `intent` is current when `memory_writer` reads it.
- `tests/test_memory_writer.py` (UPDATE) — add episode-save tests.

## Tasks & Acceptance

**Execution:**

- [x] **`workers/memory_writer.py` — save episodes on coaching turns.** Add `from db.episodic_store import save_episode` and `_EPISODE_INTENTS = frozenset({"coaching", "progress", "checkin_reply"})`. After the existing preference-extraction `try/except`, add: `if state.get("intent") in _EPISODE_INTENTS:` → build `summary = f"User: {text} Coach: {reply}".strip()[:300]`; in its own `try/except Exception` (log WARNING, swallow), call `save_episode(_sb, chat_id, summary, [])`. Keep `return {}` at the end. (AC #1, #2, #4, #5, #6.)
- [x] **`tests/test_memory_writer.py` — episode tests.** With `_llm` (returns empty `MemoryWriteDecision`), `save_memory`, `list_memories`, and `save_episode` patched: (a) `intent="coaching"` turn → `save_episode` called once with `(_sb-or-any, chat_id, summary, [])`; summary contains the user text + coach reply and `len ≤ 300`. (b) `intent="progress"` and `"checkin_reply"` → also call `save_episode`. (c) non-coaching (`intent="log_meal"` or no intent) → `save_episode` NOT called. (d) `save_episode` raises → `memory_writer_node` returns `{}`, no exception, WARNING logged. (e) return is still `{}` on a coaching save.

**Acceptance mapping:** AC #1 → (a)(b); AC #2 → (a) (≤300, joined); AC #3 → only memory_writer imports/calls save_episode (design + grep); AC #4 → (c); AC #5 → (e); AC #6 → (d).

## Design Notes

```python
# workers/memory_writer.py
from db.episodic_store import save_episode
_EPISODE_INTENTS = frozenset({"coaching", "progress", "checkin_reply"})

def memory_writer_node(state: State) -> dict:
    chat_id = state["chat_id"]
    text    = (state.get("text") or "").strip()
    reply   = (state.get("reply") or "").strip()
    if not text:
        return {}

    # 1) preference extraction (existing) — its own try/except (Groq no-op swallow)
    ...

    # 2) episode save on coaching-class turns (Story 4.2) — independent try/except
    if state.get("intent") in _EPISODE_INTENTS:
        try:
            summary = f"User: {text} Coach: {reply}".strip()[:300]
            save_episode(_sb, chat_id, summary, [])
        except Exception as exc:  # noqa: BLE001 — episode save must never affect the reply
            logger.warning("memory_writer: episode save failed (%s)", type(exc).__name__)

    return {}  # never overwrite the reply
```

Notes:
- **Separate try/except is essential:** the preference block swallows Groq's `tool_use_failed` no-op; if the episode save shared that block, an early preference exception would skip the episode. Independent handling guarantees the episode is attempted on every coaching turn (AC #1) and its own failure is isolated (AC #6).
- **Intent gate, not keyword:** episodes are for coaching-class turns only. A keyword-triggered logger turn (intent `log_*`) may still extract a *preference* but saves **no** episode (AC #4). The Story 3.5 per-turn `intent` reset means `intent` is never stale here.
- `_EPISODE_INTENTS` duplicates `graph._MEMORY_INTENTS` intentionally — importing from `graph` would create a circular import (`graph` imports `memory_writer_node`). A 3-element frozenset is cheap to restate; noted for future consolidation into `schemas`/a constants module.
- `key_topics=[]` for MVP — FR-7.3 specifies only the heuristic summary; topic extraction is a later enhancement.
- Summary format `"User: {text} Coach: {reply}"[:300]` — deterministic, no LLM call, cheap (episodic write is post-reply, AD-9).

## Verification

**Commands (deterministic):**
- `python3 -m pytest tests/ -q` — all pass incl. new episode tests.
- `python3 -c "import workers.memory_writer"` — imports cleanly.
- `grep -rn "save_episode" workers/` — only `workers/memory_writer.py` references it (AD-9).

**Manual / integration (live Supabase + Ollama):**
- Have a coaching exchange; confirm a row lands in `episodic_memory` with a ≤300-char summary scoped to the chat_id, and that a bare meal log adds none.

## Dev Agent Record

### Agent Model Used

claude-opus-4-8[1m]

### Debug Log References

- Episode save placed in its **own** try/except after the preference block — verified it fires even when the preference LLM raises the Groq no-op (independent handling).
- `_EPISODE_INTENTS` restated locally (not imported from `graph`) to avoid a circular import (`graph` imports `memory_writer_node`).

### Completion Notes List

- `memory_writer_node` now saves an episode via `save_episode(_sb, chat_id, summary, [])` when `state["intent"]` ∈ {coaching, progress, checkin_reply} (AC #1). Heuristic summary `f"User: {text} Coach: {reply}"[:300]` — no LLM summarizer (AC #2); `key_topics=[]` (MVP).
- Independent try/except swallows episode-save failures with a WARNING; reply unaffected, still returns `{}` (AC #5, #6).
- Non-coaching turns (incl. keyword-triggered logger turns with `log_*` intent) save no episode (AC #4). The Story 3.5 per-turn intent reset keeps `intent` current.
- AD-9 upheld: `save_episode` is imported/called only in `workers/memory_writer.py` (grep-verified), post-reply.

### Verification

- `python3 -m pytest tests/ -q` → **252 passed** (245 prior + 7 new), 0 regressions.
- `python3 -m pytest tests/test_memory_writer.py -q` → **20 passed**.
- `grep -rn "save_episode" workers/` (excl. tests) → only `workers/memory_writer.py` (AD-9).
- `ruff check workers/memory_writer.py tests/test_memory_writer.py` → All checks passed.

### File List

- `workers/memory_writer.py` (modified) -- import `save_episode`; `_EPISODE_INTENTS`; gated episode save (own try/except) after the preference block.
- `tests/test_memory_writer.py` (modified) -- 7 episode tests (coaching/progress/checkin save, non-coaching skip, no-intent skip, ≤300 truncation, swallow-on-failure, empty-dict return).

## Change Log

- 2026-07-01 -- Story 4.2 implemented: `memory_writer` saves an episode (heuristic ≤300-char summary, key_topics=[]) on coaching-class turns via `save_episode`, in its own swallow-safe try/except; non-coaching turns save none; still returns `{}` (AD-2/AD-9). 7 tests added, full suite green (252 passed).

## Status

done
