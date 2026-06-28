# Adversarial Architecture Review — FitAgent Spine

**Verdict:** The spine has four under-specified seams that allow two conformant implementations to build incompatibly.

---

## Hole 1 — `chat_id` type contract breaks at the cron boundary

**Units constructed:**
- Unit A: `telegram_in.py` casts `chat_id` to `str` at the Telegram boundary and passes `str` into `ainvoke`.
- Unit B: `cron/scheduler.py` fetches `chat_id` from Supabase (an integer column) and passes it as `int` into `ainvoke`.

**ADs satisfied by both:** AD-4 (scoped by `chat_id`), AD-5 (both use `ainvoke`).

**Incompatibility:** `AsyncPostgresSaver` keys the checkpoint on `thread_id = chat_id`. Unit A writes `"12345"`, Unit B reads under `12345`. The cron subprocess never resumes the bot's conversation thread — it creates a parallel orphan thread. Every cron-triggered node silently starts from a blank state.

**Tightening:** AD-4 must be extended: "`chat_id` is always `str`; cast at every ingress point, including `cron/scheduler.py`, before `ainvoke`." Add a type assertion in `build_graph_async` input validation.

---

## Hole 2 — Dual owners of `reply` when `memory_writer` re-uses the field

**Units constructed:**
- Unit A: `memory_writer_node` follows AD-2 literally — it returns only the keys it changes. A developer adds a confirmation string to `reply` ("Memory saved.") because AD-2 only says *exactly one worker per turn sets `reply`*; `memory_writer` is not classified as a worker.
- Unit B: `telegram_out` reads `state["reply"]` once after the graph ends and sends it.

**ADs satisfied by both:** AD-2 ("exactly one worker per turn sets `reply`; `memory_writer` always returns `{}`"), AD-9 (memory write is post-reply).

**Incompatibility:** AD-2 spells out `memory_writer` returns `{}` but the phrase "exactly one *worker*" leaves ambiguity about whether `memory_writer` itself may set `reply`. Unit A silently overwrites the worker's reply with its own string. Unit B reads the overwritten value and sends the wrong message to the user.

**Tightening:** Strengthen to: "`reply` is set by exactly one node per turn — the routed worker. No other node, including `memory_writer`, may return a `reply` key."

---

## Hole 3 — Embedding dimension mismatch between Phases 3 and 4 migrations

**Units constructed:**
- Unit A (Phase 3 implementer): chooses `text-embedding-3-small` (1536-dim), writes `user_memories.sql` with `VECTOR(1536)`, sets `EMBED_DIM=1536` in `settings.py`.
- Unit B (Phase 4 implementer): OQ-1 is still deferred; picks `nomic-embed-text` (768-dim) as "the same model", writes `episodic_memory.sql` with `VECTOR(768)`.

**ADs satisfied by both:** AD-8 says "Both migrations must be authored in the same deployment" but OQ-1 explicitly defers the embedding provider to before Phase 3. A Phase 4 developer reading only Phase 4 scope may re-open OQ-1.

**Incompatibility:** `db/memory_store.py` and `db/episodic_store.py` call the same `embed()` utility. With mismatched dimensions, `embed()` either silently truncates or Supabase rejects the insert. Cross-table retrieval (future merges) becomes impossible.

**Tightening:** AD-8 must be a single-deployment gate: "OQ-1 is resolved and `EMBED_DIM` is frozen before Phase 3 migration is merged. Phase 4 may not re-open OQ-1. Both SQL files must reference the same `EMBED_DIM` constant."

---

## Hole 4 — Cron subprocess compiles a second graph with `MemorySaver` in production

**Units constructed:**
- Unit A: `cron/scheduler.py` developer reads AD-6 ("Cron: `async with AsyncPostgresSaver.from_conn_string(DATABASE_URL)` per run is acceptable") and imports `build_graph_async`.
- Unit B: A second developer notices `DATABASE_URL` is absent in the CI environment (where cron runs as a scheduled GitHub Action), falls back to the AD-6 "Tests/dev" path, and ships `build_graph()` with `MemorySaver` to production cron.

**ADs satisfied by both:** AD-6 explicitly lists both `build_graph_async` (with `AsyncPostgresSaver`) and `build_graph` (with `MemorySaver`) as valid. AD-5 requires `ainvoke`, which both can do.

**Incompatibility:** Production cron uses ephemeral in-memory state — no conversation thread is resumed. The subscriber receives check-ins that ignore their full history. AD-6 does not designate `MemorySaver` as dev/test-only; it is merely listed as "Tests/dev without `DATABASE_URL`," leaving the boundary ambiguous for a production cron environment that happens to lack `DATABASE_URL`.

**Tightening:** AD-6 must add: "`build_graph()` with `MemorySaver` is forbidden in any production execution context. Production cron must validate that `DATABASE_URL` is set before graph construction and raise at startup if absent."

---

*File:* `/Users/sachinpb/PycharmProjects/fitloop/_bmad-output/planning-artifacts/architecture/architecture-fitloop-2026-06-28/review-adversarial.md`
