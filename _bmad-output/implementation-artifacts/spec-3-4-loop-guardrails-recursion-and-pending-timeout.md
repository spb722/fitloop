---
title: 'Story 3.4 — Loop Guardrails: Recursion Cap & Pending Timeout'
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
I want abandoned half-finished flows to clear themselves and the bot to never get stuck looping,
so that a forgotten confirmation or a pathological input never traps my conversation.

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Two loop hazards. (1) No explicit `recursion_limit` on graph invocations — a pathological input could run unbounded. (2) A parked flow (`stage=awaiting_*`) never times out: if a user abandons a confirmation and returns days later, triage still routes them back into the stale flow.

**Approach:** (FR-5.1) Set `recursion_limit=25` on every graph invocation in `telegram_in.py` and `cron/scheduler.py`; catch `GraphRecursionError` and log the stop reason at `WARNING`. (FR-5.2) The parking loggers (`meal_logger`, `weight_logger`, `workout_logger`) now write a `pending` payload with `created_at`. `triage` checks `pending.created_at`; if older than `settings.PENDING_TIMEOUT_HOURS` (default 24), it routes to a new `clear_pending` node that resets `stage=active`, clears `pending`, and returns a system message. Within the window, the flow resumes normally.

**Out of scope:** FR-5.3 (typing chat action for >2s ops) is explicitly deferred — "implement after Phase 3 timing data confirms which operations qualify." Not built here.

## Boundaries & Constraints

**Always:**
- `recursion_limit=25` (a constant; default 25) on both invocation configs, alongside the existing `configurable.thread_id` and tracing merge — don't disturb those.
- On `GraphRecursionError`: log `WARNING` with a stop reason; the user still gets a graceful reply (bot), or the cron run returns `None` (no crash).
- Parking loggers include `"created_at": datetime.now(timezone.utc).isoformat()` in `pending` (AD-2 note: workers setting `stage=awaiting_*` must include it).
- Timeout check reads `state.get("pending", {}).get("created_at")`; only clear when a `created_at` exists **and** is older than `PENDING_TIMEOUT_HOURS`. Missing/unparseable `created_at` → do **not** clear (fail-safe: resume).
- `clear_pending` returns `{"stage": "active", "pending": None, "reply": "I've cleared your earlier draft — feel free to start again."}` — a system message; this is the one allowed reply from a non-worker node (AD-2).
- `PENDING_TIMEOUT_HOURS` lives in `settings.py` (config, not hardcoded in triage).

**Ask First:**
- Any routing change beyond inserting the timeout→`clear_pending` branch; FR-5.3 typing indicator.

**Never:**
- Do not clear a parked flow that is within the timeout window (no premature clearing).
- Do not let the red-flag override regress: a red flag in a parked flow still routes to `red_flag` first (before the timeout check).
- Do not remove/alter existing parked-stage routing for in-window flows.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Recursion cap | any invocation | `config` includes `recursion_limit=25` | `GraphRecursionError` → WARNING; graceful reply / None |
| Pathological input | triggers unbounded loop | stops at limit, WARNING logged (not unbounded) | — |
| Logger parks flow | meal/weight/workout clarify | return includes `pending={worker, created_at}` + `stage=awaiting_*` | — |
| Expired park | `pending.created_at` > 24h ago | triage → `clear_pending`; `stage=active`, `pending=None`, system reply | — |
| Fresh park | `created_at` within 24h | resume normal parked routing (worker) | — |
| No created_at | parked, `pending` missing/`created_at` absent | do not clear; route as today | fail-safe |
| Red flag in parked | parked + red-flag text | route `red_flag` (override wins over timeout) | — |
| Cron recursion | cron hits limit | `invoke_cron_for_user` logs WARNING, returns None | — |

</frozen-after-approval>

## Acceptance Criteria

1. **Given** any graph invocation in `telegram_in.py` and `cron/scheduler.py`, **when** the graph is invoked, **then** an explicit `recursion_limit` (default 25) is set **and** hitting it logs the stop reason at `WARNING`.
2. **Given** a pathological input, **when** processed, **then** the graph stops at the recursion limit and logs a `WARNING` rather than running unbounded.
3. **Given** a worker that parks a flow, **when** it writes the `pending` payload, **then** it includes `"created_at": datetime.now(timezone.utc).isoformat()` — applied to `meal_logger`, `weight_logger`, `workout_logger`.
4. **Given** a parked stage whose `pending.created_at` is more than `PENDING_TIMEOUT_HOURS` (default 24, in settings) in the past, **when** the next message arrives and `triage` runs, **then** it routes to a new `clear_pending` node that resets `stage=active`, clears `pending`, and returns "I've cleared your earlier draft — feel free to start again."
5. **Given** a user triggered a parked flow and never replied, **when** they send a new message >24h later, **then** the parked flow is auto-cleared and the new message routes normally.
6. **Given** a parked stage whose `created_at` is within the window, **when** the user replies, **then** the flow resumes normally — no premature clearing.
7. *(Deferred — FR-5.3)* typing chat action for >2s ops: not implemented in this story.

## Code Map

- `settings.py` (UPDATE) — add `PENDING_TIMEOUT_HOURS = int(os.getenv("PENDING_TIMEOUT_HOURS", "24"))`.
- `entry/triage.py` (UPDATE) — add `_pending_expired(state)`; in the parked block (after red-flag, before worker routing) return `"clear_pending"` when expired. Import `datetime`/`timezone`, `settings`.
- `graph.py` (UPDATE) — add `clear_pending_node` (inline, like `echo_stub`); `add_node("clear_pending", ...)`; add `"clear_pending": "clear_pending"` to the `route_after_triage` conditional-edges map; `add_edge("clear_pending", END)`.
- `workers/meal_logger.py`, `workers/weight_logger.py`, `workers/workout_logger.py` (UPDATE) — add `pending={worker, created_at}` to the `awaiting_*` return.
- `channel/telegram_in.py` (UPDATE) — `recursion_limit=25` in the invoke config; catch `GraphRecursionError` → WARNING + graceful reply.
- `cron/scheduler.py` (UPDATE) — `recursion_limit=25` in `_ainvoke_cron` config; `invoke_cron_for_user` catches `GraphRecursionError` → WARNING, returns None.

## Tasks & Acceptance

**Execution:**

- [x] **`settings.py` — timeout setting.** `PENDING_TIMEOUT_HOURS: int = int(os.getenv("PENDING_TIMEOUT_HOURS", "24"))`. (AC #4.)
- [x] **`entry/triage.py` — expiry check + route.** Add `_pending_expired(state) -> bool`: read `pending.created_at`; parse ISO (treat naive as UTC); return `True` only if age > `settings.PENDING_TIMEOUT_HOURS`; `False` on missing/unparseable. In `_compute_route`, inside `if stage in _PARKED or state.get("pending")`, after the red-flag check and before worker routing: `if _pending_expired(state): return "clear_pending", "pending expired"`. (AC #4, #5, #6.)
- [x] **`graph.py` — clear_pending node + wiring.** Add `def clear_pending_node(state): return {"stage": "active", "pending": None, "reply": "I've cleared your earlier draft — feel free to start again."}`. `builder.add_node("clear_pending", clear_pending_node)`; add `"clear_pending": "clear_pending"` to the triage conditional-edges dict; `builder.add_edge("clear_pending", END)`. (AC #4.)
- [x] **Loggers — `created_at` in pending.** In `meal_logger.py` (`awaiting_meal_confirm`), `weight_logger.py` (`awaiting_weight_confirm`), `workout_logger.py` (`awaiting_workout_confirm`): add `"pending": {"worker": <parked worker>, "created_at": datetime.now(timezone.utc).isoformat()}` to the clarify/park return. Import `datetime, timezone` where missing. (AC #3.)
- [x] **`channel/telegram_in.py` — recursion cap.** Add `recursion_limit=25` to the invoke `config` (top-level key, alongside `configurable`/tracing). Add `from langgraph.errors import GraphRecursionError`; in `_handle_message`, catch it before the generic `except` → `logger.warning(...)` (stop reason) and set a graceful `reply`. (AC #1, #2.)
- [x] **`cron/scheduler.py` — recursion cap.** Add `recursion_limit=25` to `_ainvoke_cron`'s `config`. In `invoke_cron_for_user`, catch `GraphRecursionError` → `logger.warning(...)`, return None (before the generic except). (AC #1.)
- [x] **Tests.** `tests/test_cron.py`/`test_channels` or a new `tests/test_loop_guardrails.py`: (a) bot + cron invoke config carries `recursion_limit == 25`; (b) `GraphRecursionError` in the bot path → WARNING logged + reply still returned; cron → WARNING + None. `tests/test_entry_nodes.py` (triage): (c) parked stage with expired `created_at` → `route_after_triage` == `"clear_pending"`; (d) within window → normal parked worker; (e) missing `created_at` → normal routing; (f) red-flag in expired parked → still `red_flag`. `tests/test_*_logger.py`: (g) each logger's `awaiting_*` return includes `pending.created_at`. New: (h) `clear_pending_node` returns `stage=active`, `pending=None`, and the system reply.

**Acceptance mapping:** AC #1/#2 → (a)(b); AC #3 → (g); AC #4 → (c)(h); AC #5 → (c); AC #6 → (d); fail-safe → (e); red-flag precedence → (f). Full unbounded-loop behavior (#2) with a real pathological graph is covered by simulating `GraphRecursionError`; live verification is manual.

## Design Notes

```python
# entry/triage.py
from datetime import datetime, timezone
import settings

def _pending_expired(state: State) -> bool:
    pending = state.get("pending")
    created = pending.get("created_at") if isinstance(pending, dict) else None
    if not created:
        return False
    try:
        dt = datetime.fromisoformat(created)
    except (ValueError, TypeError):
        return False
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    age_hours = (datetime.now(timezone.utc) - dt).total_seconds() / 3600
    return age_hours > settings.PENDING_TIMEOUT_HOURS

# in _compute_route, parked block:
    if stage in _PARKED or state.get("pending"):
        if _has_red_flag(state.get("text", "")):
            return "red_flag", "RED FLAG in parked flow"
        if _pending_expired(state):
            return "clear_pending", "pending expired (>PENDING_TIMEOUT_HOURS)"
        if stage in _PARKED:
            return _PARKED[stage], f"parked stage={stage}"
        ...
```

```python
# graph.py
def clear_pending_node(state: State) -> dict:
    return {
        "stage": "active",
        "pending": None,
        "reply": "I've cleared your earlier draft — feel free to start again.",
    }
# ... add_node + "clear_pending" in triage edges map + add_edge("clear_pending", END)
```

```python
# channel/telegram_in.py
from langgraph.errors import GraphRecursionError
config = {"configurable": {"thread_id": chat_id}, "recursion_limit": 25, **langfuse_config(chat_id, run_id)}
try:
    result = await active_graph.ainvoke(state, config=config)
    ...
except GraphRecursionError as exc:
    logger.warning("recursion_limit hit for chat_id=%s: %s", chat_id, exc)
    reply = "That got a bit tangled — could you rephrase and try again?"
except Exception as exc:
    ...
```

Notes:
- Red-flag override stays **before** the expiry check (safety precedence).
- `clear_pending` sets `pending=None` — State's default (overwrite) reducer replaces it; `messages` is untouched.
- Loggers already return `stage=awaiting_*`; existing tests assert on `stage` only (subset), so adding `pending` won't break them.
- `recursion_limit` is a top-level config key (not under `configurable`); merging `langfuse_config` (callbacks+metadata) won't collide with it.
- The bot keeps a graceful user reply on recursion; cron returns None (its caller `_send` treats None as no_reply).

## Verification

**Commands (deterministic):**
- `python3 -m pytest tests/ -q` — all pass incl. new guardrail tests.
- `python3 -c "import graph, entry.triage, channel.telegram_in, cron.scheduler"` — import cleanly.
- `grep -n "recursion_limit" channel/telegram_in.py cron/scheduler.py` — set in both.
- `grep -n "clear_pending" graph.py entry/triage.py` — node + route wired.

**Manual / integration:**
- Park a flow, set its `pending.created_at` >24h in the past (or lower `PENDING_TIMEOUT_HOURS`), send a message → get the "cleared your earlier draft" reply and normal routing thereafter. Confirm a within-window reply resumes the flow.

## Dev Agent Record

### Agent Model Used

claude-opus-4-8[1m]

### Debug Log References

- Two config-shape assertions needed updating for the new `recursion_limit` key (expected): `test_bot_persistence::test_handle_message_config_unchanged_when_tracing_off` and `test_cron::test_invoke_cron_calls_graph_with_correct_state`.
- Pre-existing ruff debt left untouched (regions I didn't edit): `cron/scheduler.py` `__main__` E701 one-liners (from Story 1.3) and `workers/workout_logger.py` E402 import-ordering. All code added this story is ruff-clean.

### Completion Notes List

- **FR-5.1 (recursion cap):** `recursion_limit=25` added to both invoke configs (bot `_handle_message`, cron `_ainvoke_cron`). `GraphRecursionError` caught explicitly → WARNING + stop reason; bot sends a graceful reply, cron returns None. Merged alongside `configurable.thread_id` + tracing without disturbing them.
- **FR-5.2 (pending timeout):** `settings.PENDING_TIMEOUT_HOURS` (24). `triage._pending_expired` parses `pending.created_at` (naive→UTC), returns True only when older than the timeout; missing/unparseable → False (fail-safe resume). Inserted the `clear_pending` route in the parked block **after** the red-flag override (safety precedence preserved) and before worker routing.
- `graph.clear_pending_node` resets `stage=active`, `pending=None`, and returns the system message (the one non-worker reply allowed, AD-2). Wired: node + triage conditional edge + `→ END`.
- Parking loggers (`meal_logger`, `weight_logger`, `workout_logger`) now include `pending={worker, created_at}` on their `awaiting_*` returns. Existing logger tests assert `stage` (subset), so unaffected; added `created_at` assertions.
- **FR-5.3 deferred** (typing chat action) — not built, per the epic's "after Phase 3 timing data" note.

### Verification

- `python3 -m pytest tests/ -q` → **230 passed** (221 prior + net new guardrail tests; 2 config-shape tests updated), 0 regressions.
- `python3 -m pytest tests/test_loop_guardrails.py -q` → **10 passed**.
- `grep -c recursion_limit channel/telegram_in.py cron/scheduler.py` → set in both; `grep -c clear_pending graph.py entry/triage.py` → wired.
- `python3 -c "import graph, entry.triage, channel.telegram_in, cron.scheduler"` → clean.
- `ruff check` on all newly-added code → clean (9 pre-existing warnings in untouched regions remain).

### File List

- `settings.py` (modified) -- added `PENDING_TIMEOUT_HOURS`.
- `entry/triage.py` (modified) -- `_pending_expired` + `clear_pending` route in the parked block.
- `graph.py` (modified) -- `clear_pending_node` + node/edge/triage-map wiring.
- `workers/meal_logger.py`, `workers/weight_logger.py`, `workers/workout_logger.py` (modified) -- `pending={worker, created_at}` on park returns.
- `channel/telegram_in.py` (modified) -- `recursion_limit=25` + `GraphRecursionError` WARNING/graceful reply.
- `cron/scheduler.py` (modified) -- `recursion_limit=25` + `GraphRecursionError` WARNING/None.
- `tests/test_loop_guardrails.py` (new) -- 10 tests: timeout routing, clear_pending node, recursion config + error handling (bot & cron).
- `tests/test_meal_logger.py`, `tests/test_weight_logger.py`, `tests/test_workout_logger.py` (modified) -- assert `pending.created_at` on park.
- `tests/test_bot_persistence.py`, `tests/test_cron.py` (modified) -- config assertions include `recursion_limit`.

## Change Log

- 2026-07-01 -- Story 3.4 implemented: loop guardrails — `recursion_limit=25` on bot+cron invocations with `GraphRecursionError` handling (FR-5.1); parked-flow timeout via `pending.created_at` + `clear_pending` node + `PENDING_TIMEOUT_HOURS` (FR-5.2). FR-5.3 (typing) deferred. 10 tests added, full suite green (230 passed).

## Status

done
