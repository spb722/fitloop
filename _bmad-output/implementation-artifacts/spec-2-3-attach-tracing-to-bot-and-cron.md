---
title: 'Story 2.3 — Attach Tracing to Bot and Cron Runs'
type: 'feature'
created: '2026-06-29'
status: 'done'
baseline_commit: '99035521db549652836c97b19ef5b9309a17bbfb'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/spec-2-2-add-langfuse-tracing-handler.md'
  - '{project-root}/_bmad-output/planning-artifacts/architecture/architecture-fitloop-2026-06-28/ARCHITECTURE-SPINE.md'
---

## Story

As an operator of FitAgent,
I want every Telegram and cron run to emit a LangFuse trace when tracing is enabled,
so that I can see the node tree, per-node latency, and token counts grouped by user.

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Story 2.2 built the tracing factory (`utils/tracing.py`) but nothing attaches it. The bot (`channel/telegram_in.py`) and cron (`cron/scheduler.py`) invoke the graph with `config={"configurable": {"thread_id": chat_id}}` and no callbacks, so no traces are emitted.

**Approach:** Merge `langfuse_config(chat_id, run_id)` (from Story 2.2) into the existing graph-invocation `config` at both sites. When tracing is on, this adds `callbacks=[handler]` + the v3 trace `metadata` (session/user/tags); when off, `langfuse_config` returns `{}` so the config is byte-for-byte identical to today (AD-10 strict no-op). The bot already has a per-message `run_id`; cron has none, so it tags with the `trigger` name (descriptive for filtering proactive runs). This closes Epic 2.

## Boundaries & Constraints

**Always:**
- Merge so `configurable.thread_id` is preserved exactly: `config = {"configurable": {"thread_id": chat_id}, **langfuse_config(chat_id, run_id)}`.
- AD-10 strict no-op: when `ENABLE_TRACING` is false, `langfuse_config` returns `{}`, so the merged config equals the pre-tracing config — no callbacks, no overhead, no errors.
- Tracing failure must never block/delay the reply: `langfuse_config` already swallows construction errors (returns `{}`), and LangChain isolates callback errors from the run.
- Bot: reuse the existing `run_id` (`_make_run_id()`); attach in `_handle_message` to whichever graph is active (persistent or dev fallback).
- Cron: attach inside `_ainvoke_cron` for **both** branches (persistent `from_conn_string` and the dev fallback), using the `trigger` as the run tag.

**Ask First:**
- Any change to `utils/tracing.py`'s factory contract (owned by Story 2.2) or to graph topology.

**Never:**
- Do not construct the handler inline — always go through `langfuse_config` (single source; keeps the no-op + exception-safety guarantees in one place).
- Do not change the `thread_id` value/format (AD-4) or the async invocation (AD-5).
- Do not add latency to the synchronous reply (tracing is callbacks-only; no inline awaits on LangFuse).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Bot, tracing on | `ENABLE_TRACING=True` | `_handle_message` invokes with `config` = thread_id + `callbacks=[handler]` + `metadata{session/user/tags}` | — |
| Cron, tracing on | `ENABLE_TRACING=True` | `_ainvoke_cron` invokes with the same merged config (both DB and dev branches), tag = trigger | — |
| Tracing off | `LANGFUSE_PUBLIC_KEY` unset | merged config == `{"configurable": {"thread_id": chat_id}}` — identical to pre-tracing | — |
| LangFuse init fails | keys set, handler construct raises | `langfuse_config` returns `{}`; run proceeds untraced; reply unaffected | swallow (in 2.2) |
| LangFuse unreachable mid-run | handler attached, network error | user still receives reply; callback error isolated by LangChain, not awaited inline | non-blocking |

</frozen-after-approval>

## Acceptance Criteria

1. **Given** `ENABLE_TRACING` is true, **when** a Telegram message is handled in `telegram_in.py`, **then** the handler from `make_langfuse_handler(...)` is attached via the invocation `config` (`callbacks` + `configurable.thread_id`) for that invocation.
2. **Given** `ENABLE_TRACING` is true, **when** a cron run executes in `cron/scheduler.py`, **then** a handler is attached the same way so proactive runs are also traced.
3. **Given** a single Telegram message is processed with tracing on, **when** the trace is viewed in LangFuse, **then** it shows the node tree, per-node latency, and token counts, grouped by `chat_id` in the session view. *(Live-dashboard verification — manual.)*
4. **Given** `LANGFUSE_PUBLIC_KEY` is unset, **when** messages and cron runs execute, **then** the `callbacks` list is empty and behavior is byte-for-byte identical to pre-tracing (no overhead, no errors).
5. **Given** LangFuse is unreachable or errors mid-run, **when** a message is processed, **then** the user still receives their reply normally — the tracing failure does not block or delay the reply.

## Code Map

- `channel/telegram_in.py` (UPDATE) — `_handle_message` line ~92: `config = {"configurable": {"thread_id": chat_id}}`; `run_id` already exists (line ~55). Merge `langfuse_config(chat_id, run_id)`.
- `cron/scheduler.py` (UPDATE) — `_ainvoke_cron` line ~79: `config = {"configurable": {"thread_id": chat_id}}` (used by both the `from_conn_string` and dev branches). Merge `langfuse_config(chat_id, trigger)`.
- `utils/tracing.py` (READ — do not modify) — `langfuse_config(chat_id, run_id)` from Story 2.2.
- `tests/test_bot_persistence.py`, `tests/test_cron.py` (UPDATE) — add tracing-attach tests; existing config-shape assertions must still pass (tracing off in CI → `{}` merge → unchanged config).

## Tasks & Acceptance

**Execution:**

- [x] **`channel/telegram_in.py` — attach tracing.** Add `from utils.tracing import langfuse_config`. Change the config line in `_handle_message` to `config = {"configurable": {"thread_id": chat_id}, **langfuse_config(chat_id, run_id)}`. Leave the active-graph selection and `await active_graph.ainvoke(state, config=config)` unchanged. (AC #1, #4, #5.)
- [x] **`cron/scheduler.py` — attach tracing.** Add `from utils.tracing import langfuse_config` (extend the existing `from graph import ...` area). Change the config line in `_ainvoke_cron` to `config = {"configurable": {"thread_id": chat_id}, **langfuse_config(chat_id, trigger)}` so both the persistent and dev-fallback branches use it. (AC #2, #4, #5.)
- [x] **`tests/test_bot_persistence.py` — bot tracing-attach tests.** With `channel.telegram_in.langfuse_config` patched: (a) tracing on → patch returns `{"callbacks": ["H"], "metadata": {...}}`; assert `_handle_message` calls `ainvoke` with a `config` containing `configurable.thread_id == str(chat_id)` AND the merged `callbacks`/`metadata`. (b) tracing off → patch returns `{}`; assert `config == {"configurable": {"thread_id": str(chat_id)}}` (byte-for-byte, AC #4).
- [x] **`tests/test_cron.py` — cron tracing-attach test.** With `cron.scheduler.langfuse_config` patched to return `{"callbacks": ["H"], "metadata": {...}}` and `DATABASE_URL` unset (dev branch, module graph): assert `invoke_cron_for_user` → `graph.ainvoke` is awaited with a `config` merging `configurable.thread_id` + the callbacks/metadata, and that `langfuse_config` was called with `(chat_id, trigger)`. Verify the existing off-path assertions still hold (tracing off → unchanged config).

**Acceptance Criteria (verification mapping):**
- AC #1 → bot test (a).
- AC #2 → cron tracing test.
- AC #3 → live LangFuse dashboard (manual verification below).
- AC #4 → bot test (b) + existing cron `test_invoke_cron_calls_graph_with_correct_state` (tracing off → identical config).
- AC #5 → `langfuse_config` swallows construction errors (Story 2.2 tests) + callbacks-only attachment (no inline await); full mid-run-outage check is manual.

## Design Notes

Bot (`_handle_message`):

```python
from utils.tracing import langfuse_config
...
config = {"configurable": {"thread_id": chat_id}, **langfuse_config(chat_id, run_id)}
active_graph = context.application.bot_data.get("graph") or graph
result = await active_graph.ainvoke(state, config=config)
```

Cron (`_ainvoke_cron`):

```python
from utils.tracing import langfuse_config
...
config = {"configurable": {"thread_id": chat_id}, **langfuse_config(chat_id, trigger)}
# both branches use `config`:
if settings.DATABASE_URL:
    async with AsyncPostgresSaver.from_conn_string(settings.DATABASE_URL) as cp:
        g = await build_graph_async(cp)
        return await g.ainvoke(state, config=config)
return await graph.ainvoke(state, config=config)
```

Notes:
- `**langfuse_config(...)` spreads `callbacks` + `metadata` when on, nothing when off — so the off-path config is unchanged (AC #4) and the existing config-shape tests keep passing.
- Cron tags with `trigger` (e.g. `"checkin"`) rather than a random id — proactive traces are then filterable by cron type, and no new id-generation machinery is needed. (The bot keeps its existing random `run_id`.)
- Merge order puts `langfuse_config` last, but it never contains `configurable`, so `thread_id` is always preserved.

## Verification

**Commands (deterministic, no network):**
- `python3 -m pytest tests/ -q` — expected: all pass (new attach tests + unchanged off-path assertions).
- `python3 -c "import channel.telegram_in, cron.scheduler"` — imports cleanly.
- `grep -n "langfuse_config" channel/telegram_in.py cron/scheduler.py` — both sites wired.

**Manual / integration (live LangFuse — AC #3, #5):**
- With real `LANGFUSE_*` keys: send a Telegram message and run a cron trigger; confirm both appear in LangFuse with the node tree, per-node latency, token counts, and grouping by `chat_id` (session view). Simulate a LangFuse outage and confirm replies still send.

## Dev Agent Record

### Agent Model Used

claude-opus-4-8[1m]

### Debug Log References

- Existing config-shape assertions stayed green because tracing is off in CI (no `LANGFUSE_PUBLIC_KEY`), so `langfuse_config` returns `{}` and the merged config is unchanged (`cron/test_invoke_cron_calls_graph_with_correct_state` and the bot channel test both still pass).
- Pre-existing `ruff` E701 in `cron/scheduler.py`'s `__main__` one-liners (lines ~170–174) remain — unrelated to this change; my added lines are clean.

### Completion Notes List

- Bot: `_handle_message` now builds `config = {"configurable": {"thread_id": chat_id}, **langfuse_config(chat_id, run_id)}` — reusing the existing per-message `run_id`. Active-graph selection and async `ainvoke` unchanged (AC #1).
- Cron: `_ainvoke_cron` merges `langfuse_config(chat_id, trigger)` into the shared `config`, so both the persistent (`from_conn_string`) and dev-fallback branches are traced; proactive runs are tagged by trigger (AC #2).
- AD-10 strict no-op: when tracing is off, `langfuse_config` returns `{}` so the merged config is byte-for-byte identical to pre-tracing (AC #4) — verified by the off-path tests and unchanged existing assertions.
- Reply path is protected (AC #5): `langfuse_config` swallows handler-construction errors (Story 2.2) and tracing is callbacks-only (LangChain isolates callback errors; nothing awaited inline). Full mid-run-outage check is manual.
- Single source of attachment: both sites go through `langfuse_config` — no inline handler construction. `thread_id` (AD-4) and async invocation (AD-5) untouched.

### Verification

- `python3 -m pytest tests/ -q` → **207 passed** (204 prior + 3 new), 0 regressions.
- `python3 -m pytest tests/test_bot_persistence.py tests/test_cron.py -q` → **36 passed**.
- `grep -n "langfuse_config" channel/telegram_in.py cron/scheduler.py` → both sites wired.
- `python3 -c "import channel.telegram_in, cron.scheduler"` → clean.
- `ruff check` on my changes → clean (only the 3 pre-existing E701 in scheduler's `__main__`).

### File List

- `channel/telegram_in.py` (modified) -- import `langfuse_config`; merge it into the `_handle_message` invoke config (reusing `run_id`).
- `cron/scheduler.py` (modified) -- import `langfuse_config`; merge it into the `_ainvoke_cron` config (tag = trigger; both branches).
- `tests/test_bot_persistence.py` (modified) -- 2 tests: tracing-on merge + tracing-off byte-for-byte config.
- `tests/test_cron.py` (modified) -- 1 test: cron merges tracing, called with (chat_id, trigger).

## Change Log

- 2026-06-29 -- Story 2.3 implemented (closes Epic 2): attached LangFuse tracing to bot and cron graph invocations via `langfuse_config` merge — strict no-op when disabled (AD-10), reply path protected. 3 tests added, full suite green (207 passed).

## Status

done
