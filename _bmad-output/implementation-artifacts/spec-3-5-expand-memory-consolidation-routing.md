---
title: 'Story 3.5 — Expand Memory Consolidation Routing'
type: 'feature'
created: '2026-07-01'
status: 'done'
baseline_commit: '3ceaf41'
context:
  - '{project-root}/_bmad-output/planning-artifacts/epics.md'
  - '{project-root}/_bmad-output/planning-artifacts/architecture/architecture-fitloop-2026-06-28/ARCHITECTURE-SPINE.md'
---

## Story

As a FitAgent user,
I want the bot to learn from normal coaching conversations, not just keyword-tagged messages,
so that my preferences and context build up naturally over time without spurious entries from one-off logs.

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** `_should_run_memory_writer` (`graph.py`) only routes to `memory_writer` when the message contains a hard-coded preference keyword. A normal coaching turn ("what's a good recovery routine?" → "I've been feeling wiped after leg day") never reaches `memory_writer`, so durable context is lost unless the user happens to phrase it with a keyword.

**Approach:** Expand `_should_run_memory_writer` to ALSO return `"memory_writer"` when `state["intent"]` ∈ {`coaching`, `progress`, `checkin_reply`} — keeping the existing keyword fast-path unchanged (FR-6.1). All three intents route to `coach` (per the classifier's `_INTENT_ROUTES`), and `coach` already uses this function as its conditional edge, so the coach → memory_writer path aligns by construction (FR-6.2). `memory_writer` continues to return `{}` and never overwrites the reply (FR-6.3, already true). One-off logs with no keyword and a non-memory intent still route to `END` (no spurious entries).

## Boundaries & Constraints

**Always:**
- Keep the keyword fast-path (`_PREF_SIGNALS`) exactly as-is (FR-6.1) — logger turns with a preference keyword still route to `memory_writer`.
- Add intent-based routing: `state.get("intent")` ∈ {`coaching`, `progress`, `checkin_reply`} → `memory_writer` (FR-6.2). Define the set as a module constant.
- `memory_writer` returns `{}` and never sets `reply` (FR-6.3 / AD-2) — verify, don't change.
- The same `_should_run_memory_writer` is the conditional edge for the loggers AND `coach`; the change must be correct for both (loggers rarely carry a memory-intent; coach carries `coaching`/`progress`/`checkin_reply`).

**Ask First:**
- Any change to the intent vocabulary, `_INTENT_ROUTES`, or graph topology beyond this routing predicate.

**Never:**
- Do not route one-off logs ("ate dal today") to `memory_writer` absent a keyword or memory-intent — no spurious preference entries.
- Do not make `memory_writer` overwrite the prior worker's `reply`.
- Do not remove the keyword fast-path.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Route from `_should_run_memory_writer` |
|----------|--------------|----------------------------------------|
| Keyword fast-path | text has a `_PREF_SIGNALS` phrase (e.g. "I prefer") | `memory_writer` (FR-6.1, unchanged) |
| Coaching intent | `intent="coaching"`, no keyword | `memory_writer` (FR-6.2) |
| Progress intent | `intent="progress"` | `memory_writer` |
| Check-in reply | `intent="checkin_reply"` | `memory_writer` |
| One-off log | `intent="log_meal"`/`None`, no keyword | `END` (no spurious entry) |
| memory_writer result | runs after any of the above | returns `{}`, reply preserved (FR-6.3) |

</frozen-after-approval>

## Acceptance Criteria

1. **Given** the existing keyword fast-path in `_should_run_memory_writer`, **when** a logger turn with a preference keyword runs, **then** it still routes to `memory_writer` (unchanged, FR-6.1).
2. **Given** a turn whose `intent` ∈ {`coaching`, `progress`, `checkin_reply`}, **when** routing is decided after the worker, **then** the graph routes to `memory_writer` even with no keyword signal, **and** the existing `coach → memory_writer` edge aligns.
3. **Given** `memory_writer` runs, **when** it completes, **then** it returns `{}` and never overwrites the prior worker's `reply` (AD-2, FR-6.3).
4. **Given** a coaching turn with no keyword signal, **when** it completes, **then** preference extraction runs (episode save arrives once Epic 4 is live).
5. **Given** a one-off log entry such as "ate dal today", **when** it completes, **then** it does not produce a spurious preference entry (routes to `END`).

## Code Map

- `graph.py` (UPDATE) — expand `_should_run_memory_writer`: add a `_MEMORY_INTENTS` constant and an intent check before the keyword check. No topology/edge changes (coach and loggers already use this function).
- `entry/classifier.py` (READ) — `_INTENT_ROUTES` maps `coaching`/`progress`/`checkin_reply` → `coach`; `classifier_node` sets `state["intent"]`.
- `workers/memory_writer.py` (READ — verify FR-6.3, no change) — already returns `{}`.
- `tests/test_memory_routing.py` (NEW) — unit-test the predicate across all matrix rows.

## Tasks & Acceptance

**Execution:**

- [x] **`graph.py` — expand `_should_run_memory_writer`.** Add `_MEMORY_INTENTS = frozenset({"coaching", "progress", "checkin_reply"})`. In the function, before the keyword check: `if state.get("intent") in _MEMORY_INTENTS: return "memory_writer"`. Keep the `_PREF_SIGNALS` keyword check and the `END` default unchanged. Update the docstring. (AC #1, #2, #4, #5.)
- [x] **`tests/test_memory_routing.py` (new).** Import `_should_run_memory_writer` from `graph`. Assert: (a) keyword text (no intent) → `"memory_writer"` (FR-6.1); (b) `intent="coaching"` no keyword → `"memory_writer"`; (c) `intent="progress"` → `"memory_writer"`; (d) `intent="checkin_reply"` → `"memory_writer"`; (e) `intent="log_meal"` + "ate dal today" (no keyword) → `END`; (f) no intent + no keyword → `END`. Import `END` from `langgraph.graph`. (AC #1, #2, #5.)
- [x] **Verify FR-6.3 (no change).** Confirm `memory_writer_node` returns `{}` — the existing `tests/test_memory_writer.py::test_memory_writer_returns_empty_dict` covers this; reference it, add nothing new unless missing.

**Acceptance mapping:** AC #1 → test (a); AC #2 → tests (b)(c)(d) + coach uses this predicate; AC #3 → existing memory_writer empty-dict test; AC #4 → test (b) (extraction runs; episode save is Epic 4); AC #5 → test (e).

## Design Notes

```python
# graph.py
_MEMORY_INTENTS = frozenset({"coaching", "progress", "checkin_reply"})

def _should_run_memory_writer(state: State) -> str:
    """Route to memory_writer when the turn is worth consolidating:
    a coaching-class intent (coaching/progress/checkin_reply) OR a durable
    preference keyword. One-off logs without either go straight to END."""
    if state.get("intent") in _MEMORY_INTENTS:
        return "memory_writer"
    txt = (state.get("text") or "").lower()
    if any(sig in txt for sig in _PREF_SIGNALS):
        logger.debug("Preference signal detected — routing to memory_writer")
        return "memory_writer"
    return END
```

Notes:
- All three memory-intents route to `coach` (`_INTENT_ROUTES`), and `coach` already has `add_conditional_edges("coach", _should_run_memory_writer)`. So no new edge is needed — FR-6.2's "verify the coach → memory_writer edge aligns" is satisfied by the shared predicate.
- Every coaching turn now reaches `memory_writer`. When there's nothing to remember, the LLM emits no tool call and `memory_writer` swallows the Groq `tool_use_failed` no-op (existing behavior) — a logged no-op, not an error. This intentionally reverses the earlier keyword-only optimization, per FR-6.2.
- Loggers seldom set a memory-intent (their intents are `log_*`), so the keyword fast-path remains their trigger — one-off logs stay out of `memory_writer` (AC #5).
- `intent` may be `None` (turns that bypass the classifier, e.g. image-only direct routes); `None not in _MEMORY_INTENTS`, so those fall through to the keyword check — correct.

## Verification

**Commands (deterministic):**
- `python3 -m pytest tests/ -q` — all pass incl. new `tests/test_memory_routing.py`.
- `python3 -c "import graph"` — imports cleanly.
- `grep -n "_MEMORY_INTENTS" graph.py` — constant defined and used.

**Manual / integration (live):**
- A plain coaching exchange with a durable statement ("I've been skipping breakfast lately") produces a `user_memories` row after the turn, even without a keyword; a bare meal log does not.

## Dev Agent Record

### Agent Model Used

claude-opus-4-8[1m]

### Debug Log References

- Minimal, localized change — no regressions; the shared predicate is used by both loggers and coach, so the coach path picks up intent-routing automatically (no edge changes).

### Completion Notes List

- Expanded `_should_run_memory_writer` (`graph.py`): added `_MEMORY_INTENTS = frozenset({"coaching","progress","checkin_reply"})` and an intent check **before** the keyword check. Keyword fast-path (`_PREF_SIGNALS`) and `END` default unchanged (FR-6.1).
- FR-6.2 satisfied by construction: all three memory-intents route to `coach` (`_INTENT_ROUTES`), and `coach` already uses this predicate as its conditional edge — so coaching turns now reach `memory_writer` with no keyword and no new edge.
- FR-6.3 unchanged/verified: `memory_writer_node` still returns `{}` (existing `test_memory_writer_returns_empty_dict`); coaching turns with nothing to remember are the existing swallowed Groq no-op.
- No spurious entries (AC #5): one-off logs (`intent=log_*`, no keyword) → `END`.

### Review Findings Disposition

- **[Med] Stale intent reuse — FIXED.** With the Epic 1 persistent checkpointer, `intent` from a prior classifier turn survived into later classifier-bypassing turns (parked confirms like "73 kg", image-only routes, cron). Story 3.5's new intent-routing would then spuriously send those to `memory_writer`. Fix: `normalize_input_node` now resets `intent=None` at the start of every turn (before triage/classifier; triage doesn't read intent, the classifier sets it fresh). Regression test `test_normalize_input_resets_stale_intent`.
- **[Med] Memory write adds latency before the reply is sent — ACKNOWLEDGED, deferred (architecture-level).** `memory_writer` runs as the final graph node *before* `telegram_in` sends `result["reply"]`, so its embed+save is on the user-visible path. This is the **adopted architecture** (AD-9: memory_writer is the final synchronous node, after the reply is set in state) — **not introduced by 3.5**; 3.5 only makes it fire more often. A true "send reply, then save in background" is an AD-9 change with real risk: cron uses `asyncio.run(...)` which kills any fire-and-forget task on exit, so a naive `create_task` would silently drop cron memory writes. Correct fix spans `telegram_in`/`memory_writer`/AD-9 and should be its own scoped story (bot: background save after send; cron: keep synchronous). Flagged for the user; out of 3.5's routing scope.

### Verification

- `python3 -m pytest tests/ -q` → **238 passed** (230 prior + 7 routing + 1 stale-intent regression), 0 regressions.
- `python3 -m pytest tests/test_memory_routing.py -q` → **7 passed**.
- `grep -c "_MEMORY_INTENTS" graph.py` → defined + used.
- `ruff check graph.py tests/test_memory_routing.py` → All checks passed.

### File List

- `graph.py` (modified) -- `_MEMORY_INTENTS` constant + intent check in `_should_run_memory_writer`.
- `entry/normalize_input.py` (modified) -- reset `intent=None` per turn (stale-intent fix).
- `tests/test_memory_routing.py` (new) -- 7 tests across the routing matrix (keyword, 3 memory-intents, one-off log, no-signal, empty state).
- `tests/test_entry_nodes.py` (modified) -- `test_normalize_input_resets_stale_intent` regression test.

## Change Log

- 2026-07-01 -- Story 3.5 implemented (closes Epic 3): memory consolidation now routes to `memory_writer` on coaching/progress/checkin_reply intents (FR-6.2), keeping the keyword fast-path (FR-6.1) and `{}` return (FR-6.3). 7 tests added, full suite green (237 passed).
- 2026-07-01 -- Review fix: reset per-turn `intent` in `normalize_input` so stale checkpointer intent can't misroute classifier-bypassing turns to memory_writer. +1 regression test (238 passed). Latency finding (memory write before reply send) acknowledged + deferred as an AD-9-level change.

## Status

done
