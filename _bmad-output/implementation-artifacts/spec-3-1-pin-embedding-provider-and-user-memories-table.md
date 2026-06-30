---
title: 'Story 3.1 — Pin Embedding Provider & Create user_memories Table'
type: 'feature'
created: '2026-06-29'
status: 'done'
baseline_commit: '99035521db549652836c97b19ef5b9309a17bbfb'
context:
  - '{project-root}/_bmad-output/planning-artifacts/epics.md'
  - '{project-root}/_bmad-output/planning-artifacts/architecture/architecture-fitloop-2026-06-28/ARCHITECTURE-SPINE.md'
---

## Story

As a developer,
I want the embedding provider pinned in settings and the `user_memories` pgvector table created to match,
so that every later memory story builds on one frozen vector dimension that can never drift.

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Epic 3 (semantic memory) needs a single, frozen embedding dimension shared by `user_memories` (this story) and `episodic_memory` (Epic 4). If the dimension isn't pinned first, the two tables could drift apart and cross-table queries/merges become impossible (AD-8).

**Approach:** Pin the embedding provider in `settings.py` — **decided: Ollama `nomic-embed-text`, 768-dim** (zero-cost, keyless; the architecture's local/self-hosted option). Add `EMBED_MODEL`, `EMBED_DIM`, `EMBED_BASE_URL`. Author `db/user_memories.sql` with `embedding vector(768)` matching `EMBED_DIM` exactly, plus a `(chat_id, mem_type)` index. Document the env vars in `.env.example`. This story is **settings + SQL only** — `db/memory_store.py` (`embed`/`save_memory`/`retrieve`) is Story 3.2; the embedding HTTP call mechanism is not built here.

**Decision record (OQ-1 / AD-8 — now closed):** Ollama `nomic-embed-text` (768-dim) over OpenAI `text-embedding-3-small` (1536-dim). Zero cost, no API key. `EMBED_BASE_URL` defaults to Ollama's OpenAI-compatible endpoint (`http://localhost:11434/v1`) so Story 3.2 can embed via the already-installed `openai` client. **No new pip dependency, no new secret in this story.** Once this migration is committed, `EMBED_DIM=768` is frozen (AD-8): changing it requires a full re-embed migration, not a settings edit.

## Boundaries & Constraints

**Always:**
- `EMBED_DIM` is a resolved constant (768), not TBD (AD-8). The SQL `vector(N)` must equal `EMBED_DIM` exactly — add a test that asserts this so drift is impossible.
- `chat_id` is `text not null` (AD-4 isolation); index on `(chat_id, mem_type)`.
- Match existing SQL conventions (`create table if not exists`, `gen_random_uuid()`, `timestamptz default now()`, `create index if not exists`) — see `db/progress_logs.sql`.
- The migration documents (as a SQL comment) that changing `EMBED_DIM` after first write requires a full re-embed migration.

**Ask First:**
- Re-opening the provider/dimension choice (frozen by AD-8 once committed).

**Never:**
- Do not build `db/memory_store.py`, `embed()`, or any RPC here — that is Story 3.2/3.3.
- Do not remove `InMemoryStore` from `graph.py` — that is Story 3.3 (AD-7), out of scope here.
- Do not add a pip dependency or API key (Ollama is keyless; the embedding client comes in 3.2).
- Do not declare `vector(N)` with any N other than `settings.EMBED_DIM`.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Settings load | module import | `EMBED_MODEL="nomic-embed-text"`, `EMBED_DIM=768` (int), `EMBED_BASE_URL` (Ollama `/v1` default) all present | — |
| Dimension match | SQL authored | `db/user_memories.sql` declares `embedding vector(768)`, N == `EMBED_DIM` | test asserts equality |
| Table shape | SQL applied (manual) | `user_memories(id uuid PK, chat_id text not null, mem_type text, value text, embedding vector(768), created_at timestamptz default now())` + index `(chat_id, mem_type)` | — |
| pgvector ext | SQL applied | `create extension if not exists vector;` enables pgvector idempotently | — |
| Dimension change attempt | someone edits `EMBED_DIM` later | SQL comment + spec warn: requires a full re-embed data migration, not a settings edit | — |
| `.env.example` | reviewed | documents `EMBED_MODEL`, `EMBED_DIM`, `EMBED_BASE_URL` | — |

</frozen-after-approval>

## Acceptance Criteria

1. **Given** the settings module, **when** it loads, **then** `EMBED_MODEL`, `EMBED_DIM`, and `EMBED_BASE_URL` are defined (Ollama `nomic-embed-text` / 768) **and** `.env.example` documents them.
2. **Given** the chosen `EMBED_DIM`, **when** `db/user_memories.sql` is authored, **then** the `embedding` column is `vector(N)` where N exactly equals `EMBED_DIM` (768) — no mismatch.
3. **Given** the Supabase `pgvector` extension is enabled, **when** `db/user_memories.sql` is applied, **then** a `user_memories` table exists with `id` (uuid PK), `chat_id` (text, not null), `mem_type` (text), `value` (text), `embedding` (vector(N)), `created_at` (timestamptz default now()) **and** an index on `(chat_id, mem_type)`.
4. **Given** the Phase 3 migration is committed, **when** any later story (incl. Epic 4) needs an embedding dimension, **then** it reads `EMBED_DIM` from settings and does not redefine or re-open it (AD-8 freeze).
5. **Given** `EMBED_DIM` would need to change after first write, **when** that situation is considered, **then** the migration file documents that changing it requires a full re-embed migration, not a settings edit.

## Code Map

- `settings.py` (UPDATE) — add `EMBED_MODEL`, `EMBED_DIM`, `EMBED_BASE_URL` near the other provider config. Pattern: `os.getenv` like `GROQ_*`; `EMBED_DIM` cast to `int` like `MAX_CONTEXT_MESSAGES`.
- `db/user_memories.sql` (NEW) — pgvector table + `(chat_id, mem_type)` index. Follow `db/progress_logs.sql` style.
- `.env.example` (UPDATE) — add an embedding block.
- `tests/test_user_memories_schema.py` (NEW) — settings exposure + SQL/`EMBED_DIM` consistency guard.
- `db/memory_store.py`, `graph.py` (DO NOT TOUCH) — Stories 3.2 / 3.3.

## Tasks & Acceptance

**Execution:**

- [x] **`settings.py` — pin embedding provider.** Add `EMBED_MODEL: str = os.getenv("EMBED_MODEL", "nomic-embed-text")`, `EMBED_DIM: int = int(os.getenv("EMBED_DIM", "768"))`, `EMBED_BASE_URL: str = os.getenv("EMBED_BASE_URL", "http://localhost:11434/v1")`. Comment noting AD-8 freeze. (AC #1, #4.)
- [x] **`db/user_memories.sql` (new) — pgvector migration.** `create extension if not exists vector;` then `create table if not exists user_memories ( id uuid primary key default gen_random_uuid(), chat_id text not null, mem_type text, value text, embedding vector(768), created_at timestamptz not null default now() );` and `create index if not exists user_memories_chat_type_idx on user_memories (chat_id, mem_type);`. Header comment: the `vector(768)` matches `settings.EMBED_DIM` and changing the dimension after first write requires a full re-embed migration (AD-8), not a settings edit. (AC #2, #3, #5.)
- [x] **`.env.example` — document embedding vars.** Add: `EMBED_MODEL=nomic-embed-text`, `EMBED_DIM=768`, `EMBED_BASE_URL=http://localhost:11434/v1`. (AC #1.)
- [x] **`tests/test_user_memories_schema.py` (new).** (a) settings: `EMBED_MODEL` truthy, `EMBED_DIM == 768` and is `int`, `EMBED_BASE_URL` truthy. (b) drift guard: read `db/user_memories.sql`, extract the `vector(N)` integer, assert `N == settings.EMBED_DIM` (AD-8). (c) schema shape: the SQL contains `user_memories`, `chat_id text`, `not null`, `mem_type`, `value`, `embedding vector(`, `created_at`, and the `(chat_id, mem_type)` index. (d) `.env.example` documents the three embedding vars.

**Acceptance Criteria (verification mapping):**
- AC #1 → test (a) + (d).
- AC #2 → test (b): `vector(N)` == `EMBED_DIM` (the anti-drift guard).
- AC #3 → test (c): table columns + index present in the SQL. (Actual table creation is manual against Supabase — verification below.)
- AC #4 → `EMBED_DIM` is a single settings constant later stories import; nothing here re-defines it.
- AC #5 → SQL header comment documents the re-embed requirement.

## Design Notes

`db/user_memories.sql`:

```sql
-- user_memories.sql — semantic memory store (Phase 3 / Story 3.1).
-- Durable per-user preferences (training style, diet constraints, coaching style),
-- embedded for semantic retrieval by the coach.
--
-- Identity is the Telegram chat_id (text); every query is chat_id-scoped (AD-4).
--
-- IMPORTANT (AD-8): embedding is vector(768) to match settings.EMBED_DIM
-- (Ollama nomic-embed-text). This dimension is FROZEN once data exists —
-- changing EMBED_DIM later requires a full re-embed data migration of this table
-- (and episodic_memory in Epic 4), NOT just a settings edit.

create extension if not exists vector;

create table if not exists user_memories (
    id          uuid        primary key default gen_random_uuid(),
    chat_id     text        not null,
    mem_type    text,                              -- training_pref | nutrition_pref | constraint | coaching_style | context
    value       text,
    embedding   vector(768),                       -- == settings.EMBED_DIM
    created_at  timestamptz not null default now()
);

create index if not exists user_memories_chat_type_idx
    on user_memories (chat_id, mem_type);
```

Notes:
- `nomic-embed-text` is 768-dim — `EMBED_DIM=768`, `vector(768)`. The test (b) guards this equality so the two can never silently diverge.
- `EMBED_BASE_URL` defaults to Ollama's **OpenAI-compatible** endpoint (`/v1`) so Story 3.2 embeds with the existing `openai` client (no new dependency). For OpenAI instead, an operator would set `EMBED_BASE_URL`/`EMBED_MODEL`/`EMBED_DIM` via env — but the committed dimension is the source of truth for the table, so a provider swap that changes dimension means a data migration (AD-8).
- pgvector must be enabled in Supabase; `create extension if not exists vector;` makes applying the file idempotent. The `match_user_memories` RPC is Story 3.2 (not here).
- `mem_type` maps the `MemoryItem` vocabulary (FR-4.6) — no `schemas.py` change.

## Verification

**Commands (deterministic, no DB):**
- `python3 -m pytest tests/ -q` — expected: all pass incl. new schema test.
- `python3 -c "import settings; assert settings.EMBED_DIM == 768"` — dimension pinned.
- `grep -n "vector(768)" db/user_memories.sql` — dimension matches `EMBED_DIM`.
- `grep -E "EMBED_(MODEL|DIM|BASE_URL)" .env.example` — three vars documented.

**Manual / integration (live Supabase):**
- Enable pgvector and apply `db/user_memories.sql` in the Supabase SQL editor (or via `db/migrate_and_seed.py` if it runs SQL files); confirm the `user_memories` table and `(chat_id, mem_type)` index exist. Confirm an Ollama server with `nomic-embed-text` is reachable at `EMBED_BASE_URL` before Story 3.2 wiring.

## Dev Agent Record

### Agent Model Used

claude-opus-4-8[1m]

### Debug Log References

- One self-inflicted test bug: the index-presence regex used `.*` across a newline (name on one line, `on user_memories (...)` on the next). Split into two newline-tolerant assertions. Not a code issue.
- No dependency or API key added — Ollama is keyless and the embedding HTTP client is Story 3.2. No DB was touched (SQL authored only; applying it is manual against Supabase).

### Completion Notes List

- **OQ-1 / AD-8 closed (user decision):** Ollama `nomic-embed-text`, 768-dim. `settings.py` pins `EMBED_MODEL`, `EMBED_DIM=768` (int), `EMBED_BASE_URL` (Ollama OpenAI-compatible `/v1`). Comment documents the freeze.
- `db/user_memories.sql`: `create extension if not exists vector;` + `user_memories(id uuid PK, chat_id text not null, mem_type, value, embedding vector(768), created_at timestamptz default now())` + `(chat_id, mem_type)` index. Header documents the AD-8 re-embed requirement (AC #5). Matches `db/progress_logs.sql` conventions.
- `.env.example`: documents the three embedding vars.
- **Anti-drift guard (AD-8):** `tests/test_user_memories_schema.py` parses `vector(N)` from the SQL and asserts `N == settings.EMBED_DIM`, so the table dimension can never silently diverge from the configured model.
- Scope respected: no `db/memory_store.py`, no `embed()`, no RPC, no `InMemoryStore` removal — those are Stories 3.2/3.3.

### Review Findings Disposition

- **[Medium] No RLS on `user_memories`** — Acknowledged, **deferred** (approved as-is by user). This is a **project-wide posture**, not a 3.1-local defect: the app connects with the Supabase **anon key** (`SUPABASE_KEY=...anon-key`) and **no existing table** (`clients`, `progress_logs`, etc.) enables RLS — isolation is enforced in backend code via `.eq("chat_id", ...)` (AD-4). Enabling RLS *without* policies on only `user_memories` would deny the anon-key backend and break Story 3.2's reads/writes. Correct fix is a separate project-wide hardening pass (enable RLS on all per-user tables + add service-role/policy model, or switch the backend to the service-role key) before any public Supabase exposure. Tracked for a future security story.
- **[Low] Tests don't guard RLS** — Deferred with the above; add an `enable row level security` assertion once RLS is introduced project-wide.

### Verification

- `python3 -m pytest tests/ -q` → **211 passed** (207 prior + 4 new), 0 regressions.
- `python3 -m pytest tests/test_user_memories_schema.py -q` → **4 passed**.
- `python3 -c "import settings; assert settings.EMBED_DIM == 768"` → pinned.
- `grep -n "vector(768)" db/user_memories.sql` → matches `EMBED_DIM`.
- `grep -E "EMBED_(MODEL|DIM|BASE_URL)" .env.example` → three vars documented.
- `ruff check settings.py tests/test_user_memories_schema.py` → All checks passed.

### File List

- `settings.py` (modified) -- pinned `EMBED_MODEL` / `EMBED_DIM` / `EMBED_BASE_URL` (Ollama nomic-embed-text, 768; AD-8 freeze comment).
- `db/user_memories.sql` (new) -- pgvector migration: `user_memories` table + `(chat_id, mem_type)` index; vector(768) == EMBED_DIM.
- `.env.example` (modified) -- documented the three embedding vars.
- `tests/test_user_memories_schema.py` (new) -- 4 tests: settings exposure, SQL⇄EMBED_DIM drift guard, schema shape, env-example documentation.

## Change Log

- 2026-06-29 -- Story 3.1 implemented (Epic 3 begins): pinned embedding provider (Ollama nomic-embed-text, 768-dim; AD-8 frozen) in settings + `.env.example`; authored `db/user_memories.sql` pgvector migration with a SQL⇄EMBED_DIM drift-guard test. 4 tests added, full suite green (211 passed).

## Status

done
