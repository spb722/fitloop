---
title: 'Story 1.3 — Connect Cron to Persistent Graph'
type: 'feature'
created: '2026-06-29'
status: 'done'
baseline_commit: '99035521db549652836c97b19ef5b9309a17bbfb'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-1-context.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-1-2-connect-bot-to-persistent-graph.md'
  - '{project-root}/_bmad-output/planning-artifacts/architecture/architecture-fitloop-2026-06-28/ARCHITECTURE-SPINE.md'
---

## Story

As a FitAgent user who receives proactive check-ins,
I want the cron scheduler to read and write the same persistent state as the Telegram bot,
so that my proactive messages are aware of my current conversation state and history.

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** `cron/scheduler.py` still invokes the module-level graph synchronously via `graph.invoke(...)` and passes `user["chat_id"]` (an `int` from Supabase) straight through as `thread_id`. Two defects: (1) sync `invoke()` cannot use an `AsyncPostgresSaver` (AD-5), so cron can never read the persistent checkpoint the bot writes; (2) the un-cast `int` `chat_id` produces a *different* `thread_id` than the bot's `str` (AD-4), silently splitting each user's history. Result: proactive messages run against empty/foreign state.

**Approach:** Switch cron to async invocation. `invoke_cron_for_user` casts `chat_id` to `str` (AD-4) and runs `asyncio.run(...)` over an async helper. When `DATABASE_URL` is set, the helper opens a **per-run** `async with AsyncPostgresSaver.from_conn_string(DATABASE_URL)` context (short-lived process — AD-6), compiles via Story 1.1's `build_graph_async`, and `await`s `ainvoke`; the context closes the connection when the run finishes. When `DATABASE_URL` is unset (dev/CI/tests), it falls back to the module-level `MemorySaver` graph via `await graph.ainvoke(...)` (still async — AD-5). Add `ensure_production_persistence()` to the cron entrypoint so production cron refuses to run stateless. This closes Epic 1.

## Boundaries & Constraints

**Always:**
- Async invocation only (AD-5): cron uses `asyncio.run(graph.ainvoke(...))`. No `graph.invoke()` remains anywhere.
- Per-run checkpointer (AD-6): `async with AsyncPostgresSaver.from_conn_string(DATABASE_URL)` opened and closed within a single cron run — never a shared long-lived pool (that is the bot's pattern, Story 1.2).
- `chat_id` cast to `str` at the Supabase ingress boundary (AD-4): `str(user["chat_id"])` in each `run_*` loop, before it is used as `thread_id` or passed to `send_reply`/`invoke_cron_for_user`. Same `thread_id` format the bot uses.
- Connection closed cleanly when the run completes (success or error) — the `async with` context guarantees this.
- Backward compatibility (NFR-2): with `DATABASE_URL` unset, cron degrades to the module-level `MemorySaver` graph without raising. The existing scheduler helpers (`get_active_users`, cooldown logic, `_send`) keep their behavior.

**Ask First:**
- Any change to graph topology, the worker nodes (`checkin`/`weekly_summary`/`re_engagement`), or the cooldown/eligibility logic — out of scope.
- Changing `invoke_cron_for_user`'s signature `(chat_id, trigger) -> dict | None` (callers depend on it being sync).

**Never:**
- Do not use a long-lived `AsyncConnectionPool` in cron (that is the bot, Story 1.2). Cron is a short-lived subprocess.
- Do not touch `channel/telegram_in.py` or `graph.py`.
- Do not leave any sync `graph.invoke()` call in `cron/scheduler.py`.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Prod run, DB set | `DATABASE_URL` set | `invoke_cron_for_user` opens `async with from_conn_string(...)`, `build_graph_async` compiles with that saver, `await ainvoke`; connection closed on exit | exception → log + return `None` |
| Dev run, no DB | `DATABASE_URL` unset | falls back to module-level `graph` via `asyncio.run(graph.ainvoke(...))` | exception → log + return `None` |
| chat_id from Supabase | `user["chat_id"]` is `int` (e.g. `12345`) | cast to `str("12345")` before `thread_id` / `send_reply` | — |
| Same thread as bot | bot wrote `thread_id="12345"` | cron resolves the same checkpoint (`str(chat_id)` matches) | — |
| Graph error | `ainvoke` raises | `invoke_cron_for_user` logs and returns `None`; `_send` returns `"no_reply"` | no crash; loop continues to next user |
| Prod misconfig | `ENV=production`, `DATABASE_URL` empty | cron entrypoint `ensure_production_persistence()` raises `SystemExit` | hard exit before processing users |

</frozen-after-approval>

## Acceptance Criteria

1. **Given** `DATABASE_URL` is set, **when** `invoke_cron_for_user` runs, **then** it opens an `async with AsyncPostgresSaver.from_conn_string(DATABASE_URL)` context for the duration of that single run — not a shared long-lived pool.
2. **Given** `user["chat_id"]` is read from Supabase as an integer, **when** it is passed to the graph invocation as `thread_id`, **then** it is cast to `str` first — the same `thread_id` format the bot uses.
3. **Given** a user has existing conversation state (e.g. `stage=active`, recent messages), **when** the cron job fires for that user, **then** the cron invocation reads from the same persisted checkpoint as Telegram messages (same `thread_id`, same data).
4. **Given** `invoke_cron_for_user` is called, **when** the async graph invocation runs, **then** it uses `asyncio.run(graph.ainvoke(...))` — not `graph.invoke(...)`.
5. **Given** the cron run completes (successfully or with an error), **when** the `async with` context exits, **then** the database connection is cleanly closed with no leaked connections.

## Code Map

- `cron/scheduler.py` (UPDATE) — `invoke_cron_for_user` uses sync `graph.invoke` today; `run_checkins`/`run_weekly_summaries`/`run_reengagements` read `chat_id = user["chat_id"]` (int) and pass it to `_send`/`invoke_cron_for_user`; `__main__` dispatches by trigger. This story makes invocation async + persistent and casts `chat_id`.
- `graph.py` (READ — do not modify) — provides `build_graph_async(checkpointer)`, `ensure_production_persistence()`, module-level `graph` (MemorySaver).
- `settings.py` (READ) — `DATABASE_URL`, `ENV` present.
- `channel/telegram_in.py` (REFERENCE only) — Story 1.2 pattern for the bot's long-lived pool; cron deliberately differs (per-run context).
- `tests/test_cron.py` (UPDATE) — `test_invoke_cron_calls_graph_with_correct_state`, `test_invoke_cron_returns_none_on_error`, `test_run_checkins_sends_telegram`, `test_run_reengagements_sends_to_silent_user` patch `cron.scheduler.graph` and assert `.invoke(...)`. These must migrate to async (`AsyncMock` + `.ainvoke`) since the production code no longer calls sync `invoke`.

## Tasks & Acceptance

**Execution:**

- [x] **`cron/scheduler.py` — async + persistent invocation.** Add imports `asyncio`, `import settings`, `from graph import build_graph_async, ensure_production_persistence, graph`, `from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver`. Add an async helper that builds `state`/`config` and: if `settings.DATABASE_URL`, `async with AsyncPostgresSaver.from_conn_string(settings.DATABASE_URL) as cp:` → `g = await build_graph_async(cp)` → `return await g.ainvoke(state, config)`; else `return await graph.ainvoke(state, config)`. Rewrite `invoke_cron_for_user(chat_id, trigger)` to `chat_id = str(chat_id)`, then `asyncio.run(helper(...))` inside the existing try/except (log + return `None` on error). Keep the signature and return type. (AC #1, #3, #4, #5.)
- [x] **`cron/scheduler.py` — cast `chat_id` at the Supabase ingress.** In `run_checkins`, `run_weekly_summaries`, and `run_reengagements`, change `chat_id = user["chat_id"]` to `chat_id = str(user["chat_id"])` so the cast happens once at the boundary (AD-4) and flows to `_send`/`invoke_cron_for_user`. (AC #2.)
- [x] **`cron/scheduler.py` — production guard at entrypoint.** In the `__main__` block (before dispatching), call `ensure_production_persistence()` so prod cron exits rather than running against `MemorySaver`. (Edge-case matrix: prod misconfig.)
- [x] **`tests/test_cron.py` — migrate to async invocation.** Update the four graph-patching tests to use `AsyncMock` on `.ainvoke` (not `.invoke`): `test_invoke_cron_calls_graph_with_correct_state` (assert `ainvoke` awaited once with the state + `config` using a **str** `thread_id`), `test_invoke_cron_returns_none_on_error` (`ainvoke.side_effect`), `test_run_checkins_sends_telegram`, `test_run_reengagements_sends_to_silent_user`. With `DATABASE_URL` unset (conftest default), the dev branch uses the patched module-level `graph`, so patching `cron.scheduler.graph` still works.
- [x] **`tests/test_cron.py` — new coverage for the persistent + cast paths.** Add: (a) `chat_id` passed as `int` → `invoke_cron_for_user` casts to `str` in both state `chat_id` and `config` `thread_id`. (b) DB-set path — patch `cron.scheduler.AsyncPostgresSaver.from_conn_string` to return an async context manager and `build_graph_async` to an `AsyncMock`; assert `from_conn_string` is entered/exited (connection closed) and `ainvoke` awaited. (c) `ensure_production_persistence` is covered by graph.py's own tests (`tests/test_graph_checkpointer.py`); the cron entrypoint simply calls it — not separately re-tested here.

**Acceptance Criteria (verification mapping):**
- AC #1 → DB-set test enters/exits the `from_conn_string` async context (test (b)).
- AC #2 → int `chat_id` cast to `str` for state + `thread_id` (test (a)).
- AC #3 → same `thread_id` format as bot: `str(chat_id)` (covered by #2; full cross-process read requires live Postgres — manual verification).
- AC #4 → `.ainvoke` awaited, no `.invoke` (migrated tests).
- AC #5 → `async with` exit closes the connection (test (b) asserts `__aexit__`); leak-free guarantee is the context manager — full verification needs a live DB.

## Design Notes

```python
import asyncio
import settings
from graph import build_graph_async, ensure_production_persistence, graph
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

async def _ainvoke_cron(chat_id: str, trigger: str) -> dict | None:
    state = {"chat_id": chat_id, "cron_trigger": trigger}
    config = {"configurable": {"thread_id": chat_id}}
    if settings.DATABASE_URL:
        # Per-run context (AD-6): connection opens here and closes on exit.
        async with AsyncPostgresSaver.from_conn_string(settings.DATABASE_URL) as cp:
            g = await build_graph_async(cp)   # build_graph_async awaits cp.setup() (idempotent)
            return await g.ainvoke(state, config=config)
    # Dev/CI fallback: module-level MemorySaver graph, still async (AD-5).
    return await graph.ainvoke(state, config=config)

def invoke_cron_for_user(chat_id: str, trigger: str) -> dict | None:
    chat_id = str(chat_id)  # AD-4: same thread_id format as the bot
    try:
        return asyncio.run(_ainvoke_cron(chat_id, trigger))
    except Exception as exc:
        logger.error("cron %s failed for %s: %s", trigger, chat_id, exc)
        return None
```

Notes:
- `asyncio.run(...)` is called once per user inside the sync `run_*` loops — correct for a short-lived cron subprocess (no outer event loop running). Each call opens/closes its own connection (acceptable per AD-6; the process exits after the batch).
- `build_graph_async` already `await`s `cp.setup()` when present, so `AsyncPostgresSaver` table creation is handled idempotently per run — no extra `setup()` call here.
- Casting `chat_id` in the `run_*` loops (`str(user["chat_id"])`) is the AD-4 ingress cast; the defensive `str(chat_id)` inside `invoke_cron_for_user` makes the function safe regardless of caller. Existing tests pass string chat_ids, so `str()` is idempotent — `send_reply`/assertions still match.
- `from_conn_string` returns an **async context manager**; in tests, mock it with an object whose `__aenter__`/`__aexit__` are async, or use `unittest.mock.AsyncMock` appropriately.

## Verification

**Commands (deterministic, no DB):**
- `python3 -m pytest tests/ -q` — expected: all pass, including migrated + new cron tests.
- `python3 -c "import cron.scheduler"` — expected: imports cleanly.
- `grep -n "graph.invoke(" cron/scheduler.py` — expected: no matches (no sync invoke remains).

**Manual / integration (live Postgres — ACs #3, #5):**
- With `DATABASE_URL` set: have the bot write state for a `chat_id` (e.g. `stage=active`), then run `python -m cron.scheduler checkin`. Confirm the cron run resolves that user's persisted checkpoint (same `thread_id`) and the proactive reply reflects prior state; verify no leaked Postgres connections after the process exits.

## Dev Agent Record

### Agent Model Used

claude-opus-4-8[1m]

### Debug Log References

- Migrated 4 existing cron tests from sync `graph.invoke` to `AsyncMock` `graph.ainvoke`; they pass via the dev branch (DATABASE_URL unset in conftest → module-level graph).
- Pre-existing `ruff` E701 warnings in `cron/scheduler.py`'s `__main__` block (`for r in run_checkins(): print(r)` one-liners, lines ~168–172) are unrelated to this change and left untouched (no-unrelated-refactor rule). All code I added/edited is ruff-clean. Removed two pre-existing unused imports (`pytest`, `call`) from `tests/test_cron.py` since I was already editing its import line.

### Completion Notes List

- Cron now invokes the graph asynchronously (AD-5): `invoke_cron_for_user` casts `chat_id` to `str` (AD-4) and runs `asyncio.run(_ainvoke_cron(...))`.
- `_ainvoke_cron` opens a **per-run** `async with AsyncPostgresSaver.from_conn_string(DATABASE_URL)` context (AD-6) when `DATABASE_URL` is set — connection opens and closes within the single run (verified by the async-CM enter/exit test). Compiles via Story 1.1's `build_graph_async` (which awaits the idempotent `setup()`).
- Dev/CI fallback: with `DATABASE_URL` unset, uses the module-level `MemorySaver` graph via `await graph.ainvoke(...)` — still async, no sync `invoke()` anywhere (`grep` confirms).
- `chat_id` cast to `str(user["chat_id"])` at the Supabase ingress in all three `run_*` loops, so cron's `thread_id` matches the bot's format (AC #2, #3).
- `ensure_production_persistence()` called in the `__main__` entrypoint so prod cron refuses to run stateless.
- No changes to `graph.py`, `channel/telegram_in.py`, worker nodes, or cooldown/eligibility logic.
- ACs #3 (cross-process checkpoint read) and #5 (no leaked connections) are fully verifiable only against a live Postgres — covered by the manual verification step; unit tests assert the wiring (per-run context entered/exited, str thread_id, async invoke) deterministically with mocks.

### Verification

- `python3 -m pytest tests/ -q` → **192 passed** (190 prior + 2 new cron tests; 4 migrated), 0 regressions.
- `python3 -m pytest tests/test_cron.py -q` → **27 passed**.
- `grep -n "graph.invoke(" cron/scheduler.py` → no matches (no sync invoke remains; AD-5).
- `python3 -c "import cron.scheduler"` → imports cleanly.
- `ruff check tests/test_cron.py` → All checks passed. `ruff check cron/scheduler.py` → only 3 pre-existing E701 in the `__main__` one-liners (not introduced here).

### File List

- `cron/scheduler.py` (modified) -- added `_ainvoke_cron` (per-run AsyncPostgresSaver context with dev fallback); rewrote `invoke_cron_for_user` to cast `chat_id` and `asyncio.run` the async helper; cast `chat_id` to `str` in the three `run_*` loops; `ensure_production_persistence()` in `__main__`; new imports (`asyncio`, `settings`, `build_graph_async`/`ensure_production_persistence`, `AsyncPostgresSaver`).
- `tests/test_cron.py` (modified) -- migrated 4 tests to async `ainvoke`; added 2 tests (int-cast, per-run Postgres context enter/exit); removed unused `pytest`/`call` imports.

## Change Log

- 2026-06-29 -- Story 1.3 implemented (closes Epic 1): cron switched to async `ainvoke` over a per-run `AsyncPostgresSaver.from_conn_string` context (dev fallback to MemorySaver), `chat_id` cast to `str` at the Supabase ingress (AD-4), and a production persistence guard at the entrypoint. 2 cron tests added, 4 migrated; full suite green (192 passed).

## Status

done
