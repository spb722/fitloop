---
title: 'Story 1.1 — Postgres Checkpointer in graph.py'
type: 'feature'
created: '2026-06-28'
status: 'done'
baseline_commit: '99035521db549652836c97b19ef5b9309a17bbfb'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-1-context.md'
  - '{project-root}/_bmad-output/planning-artifacts/architecture/architecture-fitloop-2026-06-28/ARCHITECTURE-SPINE.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** `graph.py` ships a broken Postgres checkpointer scaffold — wrong import (`langgraph_checkpoint_postgres`), sync `PostgresSaver`, and a `from_conn_string()` misuse — so it always silently falls back to `MemorySaver`. All conversation state is lost on every restart, and production has no signal that persistence is off.

**Approach:** Add an async builder `build_graph_async(checkpointer)` that compiles the graph with an injected (Async) checkpointer and runs its idempotent `setup()`. Keep the sync `build_graph()` as the dev/test path (MemorySaver + WARNING). Add a production guard that refuses to start without `DATABASE_URL`. The bot/cron wiring that creates the real `AsyncPostgresSaver` is deferred to Stories 1.2/1.3.

## Boundaries & Constraints

**Always:**
- Async-only for the production checkpointer path (AD-5): `build_graph_async` is `async`; the caller owns the connection/pool and passes the checkpointer in.
- `build_graph_async` and `build_graph` share one node/edge wiring helper — the graph topology is defined exactly once.
- Idempotent `setup()` is invoked on the injected checkpointer when it exposes one (safe to call on every startup).
- Backward compatibility: `build_graph()` and module-level `graph = build_graph()` keep working unchanged for tests and the current `telegram_in.py` / `cron/scheduler.py` imports.

**Ask First:**
- Any change to graph topology (nodes/edges) or to the `InMemoryStore` wiring — store removal is Epic 3 (AD-7), out of scope here.

**Never:**
- Do not install or import `langgraph-checkpoint-postgres` / create an `AsyncConnectionPool` in `graph.py` — that belongs to Stories 1.2/1.3 (the callers).
- Do not remove `InMemoryStore` or change `_should_run_memory_writer` routing.
- Do not let production silently fall back to `MemorySaver`.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Dev/test build | `DATABASE_URL` unset | `build_graph()` compiles with `MemorySaver` | one WARNING log noting non-persistence |
| Async build | checkpointer injected | `build_graph_async(cp)` awaits `cp.setup()` (if present), returns graph compiled with `cp` | — |
| Idempotent setup | `setup()` called twice | second call succeeds, no error | — |
| Production misconfig | `ENV=production`, `DATABASE_URL` empty | `ensure_production_persistence()` logs error and raises `SystemExit` | hard exit, no MemorySaver fallback |
| Non-prod misconfig | `ENV!=production`, `DATABASE_URL` empty | guard is a no-op; dev fallback proceeds | — |

</frozen-after-approval>

## Code Map

- `graph.py` -- builder + checkpointer logic; holds the broken sync scaffold to replace, the shared wiring, and module-level `graph`.
- `settings.py` -- config constants; has `DATABASE_URL`, needs `ENV`.
- `channel/telegram_in.py`, `cron/scheduler.py` -- import module-level `graph`; must remain importable (migrated in 1.2/1.3).
- `tests/conftest.py`, `tests/test_gates.py`, `tests/test_memory_writer.py`, `tests/test_integration_loggers.py`, `tests/test_plan_generator.py` -- import `build_graph()`; must keep passing.

## Tasks & Acceptance

**Execution:**
- [x] `settings.py` -- add `ENV = os.getenv("ENV", "development")` -- enables the production persistence guard (AD-6).
- [x] `graph.py` -- extract a private `_wire_builder()` returning `(builder, store)` with all current nodes/edges; refactor `build_graph()` to use it and compile with `MemorySaver` + WARNING (remove the broken Postgres scaffold) -- single source of topology, clean dev path.
- [x] `graph.py` -- add `async def build_graph_async(checkpointer)`: await `checkpointer.setup()` when present, return `builder.compile(checkpointer=checkpointer, store=store)` -- production async path (AD-5/AD-6).
- [x] `graph.py` -- add `def ensure_production_persistence()`: if `settings.ENV == "production"` and not `settings.DATABASE_URL`, log error and `raise SystemExit(1)` -- no silent fallback in prod (AD-6).
- [x] `tests/test_graph_checkpointer.py` (new) -- unit-test the I/O matrix rows: dev MemorySaver fallback, `build_graph_async` with an injected MemorySaver-like checkpointer (assert setup awaited + graph compiles), and `ensure_production_persistence()` both branches.

**Acceptance Criteria:**
- Given the existing test suite, when `pytest` runs, then all prior tests still pass (no consumer of `build_graph` or module-level `graph` breaks).
- Given `ENV=production` and no `DATABASE_URL`, when `ensure_production_persistence()` runs, then it raises `SystemExit` and never returns a MemorySaver graph.
- Given an injected checkpointer, when `build_graph_async` is awaited, then the returned graph is compiled with that checkpointer and `setup()` was awaited if available.

## Design Notes

Guard `setup()` with `getattr` so the async builder is unit-testable with a `MemorySaver` (no `setup`) and still calls it for a real `AsyncPostgresSaver`:

```python
async def build_graph_async(checkpointer):
    builder, store = _wire_builder()
    setup = getattr(checkpointer, "setup", None)
    if setup is not None:
        await setup()  # idempotent table creation
    return builder.compile(checkpointer=checkpointer, store=store)
```

Note for 1.2/1.3: `langgraph-checkpoint-postgres` and `psycopg[pool]` are not yet installed and there is no dependency manifest in the repo — installing them and recording the dep is a prerequisite for those stories, not this one.

## Verification

**Commands:**
- `python3 -m pytest tests/ -q` -- expected: all pass, including the new checkpointer test.
- `python3 -c "import graph; print(type(graph.graph).__name__)"` -- expected: imports cleanly; module-level graph still compiles (CompiledStateGraph).

## Dev Agent Record

### Completion Notes

- Removed the broken Postgres scaffold from `build_graph()` (wrong import `langgraph_checkpoint_postgres`, sync `PostgresSaver`, `from_conn_string()` misuse). `build_graph()` is now the unambiguous dev/test path: always `MemorySaver` + one WARNING. No `DATABASE_URL` branching remains in `graph.py` (per the "Never install/import langgraph-checkpoint-postgres here" constraint — that wiring lands in Stories 1.2/1.3).
- Extracted `_wire_builder()` as the single source of graph topology; both `build_graph()` and `build_graph_async()` compile from it. No nodes/edges or `InMemoryStore` wiring changed (verified by the unchanged 176-test baseline).
- `build_graph_async(checkpointer)` guards `setup()` with `getattr(..., "setup", None)` so it is unit-testable with a plain `MemorySaver` (no `setup`) yet still awaits `setup()` for a real `AsyncPostgresSaver`. The caller owns the connection/pool (AD-5).
- `ensure_production_persistence()` reads `settings.ENV`/`settings.DATABASE_URL` at call time, so it picks up env changes and is monkeypatch-testable. No-op outside production.
- Backward compatibility confirmed: module-level `graph = build_graph()` still compiles to `CompiledStateGraph`; all prior consumers of `build_graph()` pass unchanged.

### Verification

- `python3 -m pytest tests/ -q` → **184 passed** (176 prior + 8 new), 0 regressions.
- `python3 -m pytest tests/test_graph_checkpointer.py -q` → **8 passed** (all I/O-matrix rows).
- `python3 -c "import graph; print(type(graph.graph).__name__)"` → `CompiledStateGraph`.
- `ruff check graph.py settings.py tests/test_graph_checkpointer.py` → All checks passed.

### File List

- `graph.py` (modified) -- extracted `_wire_builder()`; refactored `build_graph()`; added `build_graph_async()` and `ensure_production_persistence()`; import `settings`.
- `settings.py` (modified) -- added `ENV`.
- `tests/test_graph_checkpointer.py` (new) -- 8 unit tests covering the I/O & edge-case matrix.

## Change Log

- 2026-06-29 -- Story 1.1 implemented: replaced broken Postgres scaffold with async checkpointer builder + production persistence guard; single-source graph topology via `_wire_builder()`. 8 tests added, full suite green (184 passed).

## Status

done
