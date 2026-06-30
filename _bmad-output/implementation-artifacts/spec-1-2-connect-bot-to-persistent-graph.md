---
title: 'Story 1.2 — Connect Bot Process to Persistent Graph'
type: 'feature'
created: '2026-06-29'
status: 'done'
baseline_commit: '99035521db549652836c97b19ef5b9309a17bbfb'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-1-context.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-1-1-postgres-checkpointer.md'
  - '{project-root}/_bmad-output/planning-artifacts/architecture/architecture-fitloop-2026-06-28/ARCHITECTURE-SPINE.md'
---

## Story

As a Telegram user mid-way through onboarding or a parked flow,
I want my conversation state to survive a bot restart,
so that I don't have to start over every time the server redeploys.

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** `channel/telegram_in.py` imports the module-level `graph` (`from graph import graph`), which is compiled with a non-persistent `MemorySaver` (the dev/test path from Story 1.1). Every bot restart/redeploy wipes all conversation state — mid-onboarding users, parked confirmation flows, and history. Story 1.1 added `build_graph_async(checkpointer)` and `ensure_production_persistence()` but nothing calls them yet.

**Approach:** Wire the long-running bot to a durable graph. At startup, when `DATABASE_URL` is set, build **one** `psycopg_pool.AsyncConnectionPool` (held for the process lifetime), wrap it in an `AsyncPostgresSaver`, and compile the persistent graph via `build_graph_async(...)`. Hold that compiled graph on the PTB `Application` and use it in `_handle_message`. Close the pool cleanly on shutdown. When `DATABASE_URL` is unset (dev), keep using the module-level `MemorySaver` graph (current ergonomics). Call `ensure_production_persistence()` at startup so production refuses to start silently stateless. Cron wiring is Story 1.3.

## Boundaries & Constraints

**Always:**
- Build the `AsyncConnectionPool` **once** at startup and hold it for the process lifetime (AD-6) — never per message. Construct it with `kwargs={"autocommit": True}` (Psycopg 3 requirement for the LangGraph checkpointer).
- Compile the persistent graph exactly once at startup via `build_graph_async(checkpointer)` (from Story 1.1) — do not re-wire topology here.
- `chat_id` is cast to `str` before use as `thread_id` (AD-4). `_handle_message` already does `chat_id = str(message.chat_id)`; preserve that.
- Async-only invocation (AD-5): keep `await graph.ainvoke(...)`. No sync `graph.invoke()`.
- Call `ensure_production_persistence()` during startup, before serving traffic.
- Close the pool on shutdown (no leaked connections).

**Ask First:**
- Any change to graph topology, node/edge wiring, or `_should_run_memory_writer` (owned by `graph.py`; out of scope here).
- Adding dependencies beyond `langgraph-checkpoint-postgres` and `psycopg[binary,pool]` (already approved).

**Never:**
- Do not use `async with AsyncPostgresSaver.from_conn_string()` as a per-request context manager in the bot — it closes the connection after each turn (AD-6). That per-run pattern is for cron (Story 1.3) only.
- Do not break the dev path: with `DATABASE_URL` unset, the bot must still run on the module-level `MemorySaver` graph without raising.
- Do not change `cron/scheduler.py` — that is Story 1.3.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Prod startup, DB set | `DATABASE_URL` set | One `AsyncConnectionPool(kwargs={"autocommit": True})` opened; `AsyncPostgresSaver` built; `build_graph_async` compiles persistent graph; held on app for process lifetime | startup fails loudly if pool/setup errors |
| Dev startup, no DB | `DATABASE_URL` unset, `ENV!=production` | `ensure_production_persistence()` is a no-op; bot serves with module-level `MemorySaver` graph | one WARNING (from `build_graph`) noting non-persistence |
| Prod misconfig | `ENV=production`, `DATABASE_URL` empty | `ensure_production_persistence()` raises `SystemExit`; bot never starts | hard exit, no MemorySaver fallback |
| Message handling | int `chat_id` from Telegram | cast to `str`; used as `thread_id`; routed through the active (persistent or dev) graph via `ainvoke` | existing try/except reply path unchanged |
| Restart mid-onboarding | `stage=onboarding` persisted | after restart, next message resumes with `stage="onboarding"` (not reset) | — (verified against live Postgres) |
| Restart parked flow | `stage=awaiting_*`, `pending` set | after restart, `pending` restored; triage routes back into the parked flow | — (verified against live Postgres) |
| Shutdown | process stops | pool closed cleanly; no leaked connections | close guarded; swallow/log close errors |

</frozen-after-approval>

## Acceptance Criteria

1. **Given** `DATABASE_URL` is set, **when** the bot starts up (in `telegram_in.py`), **then** an `AsyncConnectionPool` is created once with `kwargs={"autocommit": True}` and held for the lifetime of the process — not per message.
2. **Given** a Telegram message arrives with an integer `chat_id`, **when** `_handle_message` processes it, **then** `chat_id` is cast to `str` before it is used as `thread_id` in the graph config.
3. **Given** a user was mid-onboarding (`stage=onboarding`) before the bot restarted, **when** they send their next message after the restart, **then** `state.stage` is still `"onboarding"` — not reset to default.
4. **Given** a user had a parked flow (`stage=awaiting_meal_confirm`) before the bot restarted, **when** they send their next message after the restart, **then** `state.pending` is restored **and** the triage gate routes them back into the confirm flow correctly.
5. **Given** `graph.get_state(config)` is called for an existing `chat_id` immediately after a restart, **when** the call completes, **then** it returns the prior snapshot — not an empty state.

## Code Map

- `channel/telegram_in.py` (UPDATE) — currently `from graph import graph`; `build_app()` builds a PTB `Application` with no async startup hook; `_handle_message` invokes the module-level graph. This story adds startup/shutdown hooks and selects the active graph.
- `graph.py` (READ — do not modify) — provides `build_graph_async(checkpointer)`, `ensure_production_persistence()`, and the module-level `graph` (MemorySaver). Reuse, don't change.
- `settings.py` (READ) — `DATABASE_URL`, `ENV`, `TELEGRAM_BOT_TOKEN` already present (`ENV` added in Story 1.1).
- `cron/scheduler.py` (DO NOT TOUCH) — Story 1.3.
- `requirements.txt` (NEW) — first dependency manifest for the repo.
- `tests/test_bot_persistence.py` (NEW) — wiring/fallback/shutdown unit tests with mocked pool + saver.

## Tasks & Acceptance

**Execution:**

- [x] **Dependencies & manifest.** Install `langgraph-checkpoint-postgres` (compatible with installed `langgraph-checkpoint==2.1.1` / `langgraph==1.0.0a3`) and `psycopg[binary,pool]`. Create `requirements.txt` at repo root capturing the project's direct runtime dependencies (enumerate from current imports + installed versions), including the two new packages. (Prereq for AC #1.)
- [x] **Startup hook in `telegram_in.py`.** Add an async `post_init(app)` registered via `Application.builder()...post_init(post_init)`. In it: call `ensure_production_persistence()`; if `settings.DATABASE_URL` is set, create one `AsyncConnectionPool(settings.DATABASE_URL, kwargs={"autocommit": True}, open=False)`, `await pool.open()`, build `AsyncPostgresSaver(pool)`, `g = await build_graph_async(checkpointer)`, and stash `g` + `pool` on `app.bot_data` (e.g. `app.bot_data["graph"]`, `app.bot_data["pool"]`). If `DATABASE_URL` is unset, leave `bot_data["graph"]` unset (dev path falls back to module-level graph). Log which path was taken. (AC #1, #3, #4, #5.)
- [x] **Shutdown hook in `telegram_in.py`.** Add an async `post_shutdown(app)` registered via the builder that closes `app.bot_data["pool"]` if present (`await pool.close()`), guarded so a missing/closed pool does not raise. (No leaked connections.)
- [x] **Select active graph in `_handle_message`.** Resolve the graph from `context.application.bot_data.get("graph")`, falling back to the module-level `graph` when absent (dev). Keep `chat_id = str(...)`, the `config = {"configurable": {"thread_id": chat_id}}` shape, and the existing `await <graph>.ainvoke(...)` + try/except/typing logic unchanged. (AC #2.)
- [x] **Tests — `tests/test_bot_persistence.py` (new).** With `psycopg_pool.AsyncConnectionPool` and `langgraph.checkpoint.postgres.aio.AsyncPostgresSaver` patched/mocked (no real DB): (a) DB-set path — `post_init` opens the pool with `kwargs={"autocommit": True}`, calls `build_graph_async`, and stores graph+pool on `bot_data`; pool opened exactly once. (b) Dev path — `DATABASE_URL` unset → `bot_data` has no `graph`; `_handle_message` uses the module-level graph. (c) `ensure_production_persistence()` is invoked by `post_init`. (d) `post_shutdown` closes the pool; no-op when absent. (e) `_handle_message` casts an int `chat_id` to `str` in the `thread_id` config. Use `asyncio`/`AsyncMock`.

**Acceptance Criteria (verification mapping):**
- AC #1 → pool created once with `kwargs={"autocommit": True}`, held on `app.bot_data` (test (a)); reused across messages (not reconstructed in `_handle_message`).
- AC #2 → `thread_id` is `str` (test (e); `_handle_message` already casts).
- AC #3, #4, #5 → require a **live Postgres**: persisted `stage`/`pending` survive a simulated restart and `graph.get_state(config)` returns the prior snapshot. Covered by the manual/integration verification below (unit tests use mocks; no real DB in CI).

## Design Notes

Canonical long-running pattern (AD-6) — pool held for process lifetime, not `from_conn_string` per request:

```python
from psycopg_pool import AsyncConnectionPool
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from graph import build_graph_async, ensure_production_persistence

async def post_init(app):
    ensure_production_persistence()  # raises SystemExit in prod if DATABASE_URL unset
    if settings.DATABASE_URL:
        pool = AsyncConnectionPool(
            settings.DATABASE_URL,
            kwargs={"autocommit": True},  # Psycopg 3 requirement for the checkpointer
            open=False,                   # opening in __init__ is deprecated
        )
        await pool.open()
        checkpointer = AsyncPostgresSaver(pool)
        app.bot_data["graph"] = await build_graph_async(checkpointer)
        app.bot_data["pool"] = pool
        logger.info("Bot using AsyncPostgresSaver (persistent)")
    else:
        logger.warning("DATABASE_URL unset — bot using module-level MemorySaver graph (non-persistent)")

async def post_shutdown(app):
    pool = app.bot_data.get("pool")
    if pool is not None:
        await pool.close()

# builder:
Application.builder().token(...).post_init(post_init).post_shutdown(post_shutdown).build()
```

`_handle_message` selects the active graph:

```python
g = context.application.bot_data.get("graph") or graph  # persistent if wired, else dev MemorySaver
result = await g.ainvoke(state, config={"configurable": {"thread_id": chat_id}})
```

Notes:
- `AsyncPostgresSaver(pool)` does **not** need `await checkpointer.setup()` here — Story 1.1's `build_graph_async` already calls `setup()` when present, so table creation is idempotently handled inside the builder.
- PTB runs its own event loop; `post_init`/`post_shutdown` are the supported async startup/shutdown hooks, so we never create a competing loop.
- `langgraph==1.0.0a3` is an alpha; pick the `langgraph-checkpoint-postgres` release that resolves against `langgraph-checkpoint==2.1.1` (the dev step confirms at install time). Record the resolved version in `requirements.txt`.

## Verification

**Commands (deterministic, no DB):**
- `python3 -m pytest tests/ -q` — expected: all prior tests pass + new `tests/test_bot_persistence.py` passes.
- `python3 -c "import channel.telegram_in"` — expected: imports cleanly (new packages installed).
- `python3 -m pip check` (optional) — dependency tree consistent after install.

**Manual / integration (live Postgres — ACs #3–#5):**
- With `DATABASE_URL` set to a real Postgres: start the bot, drive a user to `stage=onboarding` (or a parked `awaiting_*` flow), stop the process, restart, send a message → state resumes (stage/pending preserved); `graph.get_state({"configurable": {"thread_id": chat_id}})` returns the prior snapshot, not empty.

## Dev Agent Record

### Agent Model Used

claude-opus-4-8[1m]

### Debug Log References

- **Dependency conflict resolved.** `pip install langgraph-checkpoint-postgres` (unpinned) pulled `langgraph-checkpoint-postgres 3.1.0`, which dragged `langgraph-checkpoint` up to `4.1.1` — incompatible with `langgraph 1.0.0a3` (`requires <3.0.0,>=2.1.0`) and it broke the whole suite (`Reviver.__init__() got an unexpected keyword argument 'allowed_objects'`). Pinned `langgraph-checkpoint-postgres==2.0.25` + `langgraph-checkpoint==2.1.2` (the 2.x postgres line tracks checkpoint 2.x). Suite recovered to green. Recorded the pins + rationale in `requirements.txt`.
- One existing test (`tests/test_channels.py::test_handle_text_routes_to_graph`) used a bare `MagicMock()` context, so `context.application.bot_data.get("graph")` returned a truthy auto-mock instead of `None`. Set `context.application.bot_data = {}` so it exercises the real dev-fallback path (module graph). Not a behavior regression — a mock-realism fix.

### Completion Notes List

- Wired the long-running bot to a durable graph (AD-6): `post_init` opens one `AsyncConnectionPool(kwargs={"autocommit": True})`, builds `AsyncPostgresSaver`, and compiles via Story 1.1's `build_graph_async`. Pool + graph held on `app.bot_data` for the process lifetime — never per message.
- `post_shutdown` closes the pool (guarded; no-op when absent).
- `_handle_message` selects `context.application.bot_data.get("graph") or graph` — persistent when wired, module-level `MemorySaver` in dev. `chat_id` stays `str()`-cast for `thread_id` (AC #2); async `ainvoke` and the typing/try-except path unchanged (AD-5).
- `ensure_production_persistence()` runs at startup, so production refuses to boot stateless.
- Did not touch `cron/scheduler.py` (Story 1.3) or `graph.py` topology.
- ACs #3–#5 (state survives a real restart) require a live Postgres — covered by the manual verification steps, not CI. Unit tests are deterministic with mocked pool/saver.

### Verification

- `python3 -m pytest tests/ -q` → **190 passed** (184 prior + 6 new), 0 regressions.
- `python3 -m pytest tests/test_bot_persistence.py -q` → **6 passed**.
- `python3 -c "import channel.telegram_in"` → imports cleanly with new deps.
- `ruff check channel/telegram_in.py tests/test_bot_persistence.py tests/test_channels.py` → All checks passed.
- `python3 -m pip check` → only a pre-existing, unrelated `langgraph-checkpoint-sqlite`/`aiosqlite` flag; no postgres/psycopg/langgraph-core conflicts.

### File List

- `requirements.txt` (new) -- first dependency manifest; pins the LangGraph/LangChain stack, `psycopg[binary,pool]`, Telegram/Supabase/HTTP/config, and pytest.
- `channel/telegram_in.py` (modified) -- added `post_init`/`post_shutdown` hooks; registered them in `build_app()`; `_handle_message` selects the active (persistent-or-dev) graph; new imports for `AsyncConnectionPool`, `AsyncPostgresSaver`, `build_graph_async`, `ensure_production_persistence`.
- `tests/test_bot_persistence.py` (new) -- 6 unit tests for the wiring/fallback/shutdown/str-cast matrix rows (mocked pool + saver).
- `tests/test_channels.py` (modified) -- made the context's `bot_data` a real dict so the existing test exercises the dev-fallback path.

## Change Log

- 2026-06-29 -- Story 1.2 implemented: bot startup builds a durable `AsyncPostgresSaver` graph over a process-lifetime `AsyncConnectionPool` (autocommit), with dev fallback to `MemorySaver` and a production persistence guard; pool closed on shutdown. Added `requirements.txt` (first manifest); pinned `langgraph-checkpoint-postgres==2.0.25`/`langgraph-checkpoint==2.1.2` to stay compatible with `langgraph 1.0.0a3`. 6 tests added, full suite green (190 passed).

## Status

done
