# Epic 1 Context: Durable Conversations

<!-- Compiled from planning artifacts. Edit freely. Regenerate with compile-epic-context if planning docs change. -->

## Goal

FitAgent must survive process restarts and redeploys without losing any user state. Today the graph compiles with an in-memory `MemorySaver`, so every mid-onboarding flow, parked confirmation flow, and conversation history is wiped whenever the bot process restarts — forcing users to start over. This epic replaces that fallback with a durable Postgres-backed checkpointer (`AsyncPostgresSaver`) wired into both the long-running Telegram bot and the short-lived cron scheduler, so conversation state resumes exactly where it left off. Local development and tests keep their in-memory ergonomics, while production refuses to start silently stateless.

## Stories

- Story 1.1: Implement Postgres Checkpointer in graph.py
- Story 1.2: Connect Bot Process to Persistent Graph
- Story 1.3: Connect Cron to Persistent Graph

## Requirements & Constraints

- Replace the `MemorySaver` fallback with a working `AsyncPostgresSaver` pointed at `settings.DATABASE_URL`, using package `langgraph-checkpoint-postgres` (import from `langgraph.checkpoint.postgres.aio`).
- Call the checkpointer's one-time `setup()` (table creation) on startup; it must be idempotent — safe to call on every startup against fresh or already-migrated databases.
- When `DATABASE_URL` is unset (local/dev/CI), fall back to `MemorySaver` and emit one `WARNING`-level log noting the fallback. This preserves current dev ergonomics.
- Keep `thread_id` equal to `chat_id`. Verify cron invocation resolves to the same persisted state as the bot after the async migration (same `thread_id`, same data).
- Invoke the graph asynchronously (`ainvoke`) everywhere after this epic. Cron's sync handler wraps the async call with `asyncio.run(...)`.
- Backward compatibility: this phase must ship independently. Missing `DATABASE_URL` outside production degrades to current behavior without raising.
- The existing test suite must continue to pass unmodified — tests import the sync `build_graph()` path.
- Success is demonstrable: a user mid-onboarding (`stage=onboarding`) or with a parked flow (`stage=awaiting_*`, `pending` set) resumes correctly after a restart, and `graph.get_state(config)` returns the prior snapshot rather than empty state.

## Technical Decisions

**AD-4 — `chat_id` as `str` at all ingress.** `chat_id` must be cast to `str` at *every* ingress boundary before it is used as `thread_id`: in `telegram_in.py` (receives `int` from python-telegram-bot) and in `cron/scheduler.py` (reads `int` from the Supabase `clients` table → `str(user["chat_id"])`). An `int`/`str` mismatch silently produces a different `thread_id` in the checkpointer, splitting one user's conversation history across invocation contexts. Every Supabase query stays scoped by `chat_id`.

**AD-5 — Async invocation only.** After this epic the graph is always invoked via `ainvoke()`. No sync `graph.invoke()` may exist in any code path that uses `AsyncPostgresSaver`. `telegram_in.py` already invokes async; `cron/scheduler.py` must switch `invoke_cron_for_user` to `asyncio.run(graph.ainvoke(...))`. Mixing sync and async breaks the `AsyncPostgresSaver` async interface.

**AD-6 — Checkpointer lifecycle: two contexts.** There are three distinct compilation/lifecycle patterns:
- *Bot (long-running):* Build `AsyncPostgresSaver` once from a `psycopg_pool.AsyncConnectionPool` constructed with `kwargs={"autocommit": True}` (a Psycopg 3 requirement for the LangGraph checkpointer). Hold the pool for the process lifetime — not per message. `graph.py` exports `async def build_graph_async(checkpointer)`; `build_app()` in `telegram_in.py` calls it once at startup. Do **not** use `async with from_conn_string()` as a per-request context manager in the bot — it would close the connection after each turn.
- *Cron (short-lived):* `async with AsyncPostgresSaver.from_conn_string(DATABASE_URL)` per run is acceptable and correct — the process exits after the run, and the context must close cleanly with no leaked connections.
- *Tests / dev without `DATABASE_URL`:* module-level `build_graph()` keeps compiling with `MemorySaver`. Tests import `build_graph()`, not `build_graph_async()`.
- *Production startup assertion:* if `settings.ENV == "production"` (or equivalent) and `DATABASE_URL` is absent at startup, the process must log an error and exit — never silently fall back to `MemorySaver`, which would lose state on restart without warning.

**Topology unchanged.** This epic adds a persistence layer only; it does not change the single flat `StateGraph`, the entry pipeline, the triage gate, or the one-worker-per-turn routing shape (AD-1). State mutation protocol is preserved (AD-2): nodes return only changed keys; `messages` is append-only.

**Stack additions.** `langgraph-checkpoint-postgres` and `psycopg[binary,pool]` (async connection pool) are new dependencies for this epic; pin versions at implementation.

**Files touched.** `graph.py` (add `build_graph_async`, keep `build_graph`), `channel/telegram_in.py` (pool + startup wiring + `str` cast), `cron/scheduler.py` (`async with` per run + `asyncio.run(ainvoke)` + `str` cast), `settings.py` (`DATABASE_URL`, production-env detection).

## Cross-Story Dependencies

- Story 1.1 establishes `build_graph_async()` and the idempotent `setup()`; Stories 1.2 (bot) and 1.3 (cron) both depend on it.
- Stories 1.2 and 1.3 must agree on `thread_id` format — both cast `chat_id` to `str` — so cron and bot read/write the same checkpoint for a given user. Verifying this shared-state read is an explicit acceptance criterion of Story 1.3.
- Downstream epics depend on this one: Epic 2 (tracing) attaches handlers to the same async invocations and `configurable.thread_id`; later memory epics assume durable per-`chat_id` state. Single-process constraint: `thread_id = chat_id` with `AsyncPostgresSaver` does not support concurrent processes for the same `chat_id` (revisit before any multi-instance deploy).
