---
title: 'Story 4.1 — Create episodic_memory Table & Store Module'
type: 'feature'
created: '2026-07-01'
status: 'done'
baseline_commit: 'b36444c'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/spec-3-2-build-semantic-memory-store-module.md'
  - '{project-root}/_bmad-output/planning-artifacts/architecture/architecture-fitloop-2026-06-28/ARCHITECTURE-SPINE.md'
---

## Story

As a developer,
I want an `episodic_memory` pgvector table and a `db/episodic_store.py` module that inherits the frozen embedding dimension,
so that past events can be saved and retrieved by similarity with the same isolation guarantees as user memories.

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The coach can retrieve durable *preferences* (Epic 3) but has no memory of past *events* ("your shoulder issue last month"). Episodic memory needs its own table + store, built on the same frozen embedding space so it never diverges from `user_memories`.

**Approach:** Mirror Epic 3's memory store for episodes. Add `db/episodic_memory.sql` — an `episodic_memory` table (`embedding vector(768)` == `settings.EMBED_DIM`, AD-8) with a `chat_id` index and the `match_episodic_memory` RPC (mandatory `p_chat_id`). Add `db/episodic_store.py` with `save_episode`, `retrieve_relevant_episodes` (top_k=3), and `delete_episodic_memories` (NFR-7), reusing `db.memory_store.embed` so both tables share one embedding model (AD-8). Episodes are **append-only** (each coaching turn is a new row — no upsert/uniqueness). This is the table + store only; saving after coaching turns (4.2) and coach recall (4.3) come next.

## Boundaries & Constraints

**Always:**
- Reuse the frozen dimension: `embedding vector(768)` == `settings.EMBED_DIM` (AD-8) — do NOT introduce or re-open a dimension. Add a drift-guard test (SQL `vector(N)` == `EMBED_DIM`).
- Reuse `db.memory_store.embed` (one embedding model across both tables, AD-8) — do not build a second client.
- `chat_id` isolation (AD-4/NFR-1): `save_episode`/`delete` scoped by `chat_id`; `match_episodic_memory` takes **mandatory** `p_chat_id` and filters on it.
- Append-only: `save_episode` INSERTs a new row (episodes accumulate; no one-per-type merge, no upsert).
- `retrieve_relevant_episodes` returns `[{summary, key_topics, similarity}]`, ≤ `top_k` (default **3**, tighter than preferences' 5 — NFR-3 hot-path bound).
- Match existing SQL/module conventions (`db/user_memories.sql`, `db/memory_store.py`).

**Ask First:**
- Changing `EMBED_DIM`/provider (frozen — AD-8) or the episode schema.
- Wiring `memory_writer`/`coach` to episodes — that is Stories 4.2/4.3.

**Never:**
- Do not declare `vector(N)` with any N other than `settings.EMBED_DIM`.
- Do not let any RPC/query return rows for another `chat_id` (AD-4).
- Do not call `save_episode`/retrieve from a worker here (4.2/4.3 own that).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior |
|----------|--------------|---------------------------|
| Dimension match | SQL authored | `episodic_memory.embedding` is `vector(768)` == `EMBED_DIM` (drift-guard test) |
| Table shape | SQL applied | `episodic_memory(id uuid PK, chat_id text not null, summary text, key_topics text[], embedding vector(768), created_at timestamptz default now())` + index on `chat_id` |
| Save episode | `save_episode(sb, chat_id, summary, key_topics)` | embed(summary) → INSERT `{chat_id, summary, key_topics, embedding}` (append-only) |
| Retrieve | query + chat_id | RPC `match_episodic_memory(query_embedding, p_chat_id, match_count)` → `[{summary, key_topics, similarity}]` ≤ top_k(3) |
| RPC defn | `match_episodic_memory` | `p_chat_id` mandatory; filters `where chat_id = p_chat_id`; cosine order |
| Isolation | users A and B have episodes | retrieve for A returns zero B rows |
| Delete | deletion request | all `episodic_memory` rows for `chat_id` removed (NFR-7) |

## Acceptance Criteria

1. **Given** `EMBED_DIM` pinned in settings (Epic 3), **when** `db/episodic_memory.sql` is authored, **then** `embedding` is `vector(N)` where N equals the same `EMBED_DIM` — no new/re-opened dimension (AD-8).
2. **Given** pgvector enabled, **when** `db/episodic_memory.sql` is applied, **then** an `episodic_memory` table exists with `id` (uuid PK), `chat_id` (text), `summary` (text), `key_topics` (text[]), `embedding` (vector(N)), `created_at` (timestamptz) **and** an index on `chat_id`.
3. **Given** a summary + key topics, **when** `save_episode(sb, chat_id, summary, key_topics)` is called, **then** it embeds the `summary` and inserts a new `chat_id`-scoped row.
4. **Given** a query + `chat_id`, **when** `retrieve_relevant_episodes(sb, chat_id, query, top_k=3)` is called, **then** it returns up to `top_k` episodes via RPC `match_episodic_memory(query_embedding, p_chat_id, match_count)`.
5. **Given** the `match_episodic_memory` RPC, **when** defined, **then** `p_chat_id` is mandatory and the query filters on it — no other `chat_id`'s rows returned.
6. **Given** two users A and B with episodes, **when** `retrieve_relevant_episodes` runs for A, **then** an isolation test confirms zero B episodes returned (NFR-1).
7. **Given** a user-data deletion request, **when** the deletion utility runs, **then** a `chat_id`-scoped delete removes all that user's `episodic_memory` rows (NFR-7).

## Code Map

- `db/episodic_memory.sql` (NEW) — table + `chat_id` index + `match_episodic_memory` RPC (module map places the RPC here). Mirror `db/user_memories.sql`.
- `db/episodic_store.py` (NEW) — `save_episode`, `retrieve_relevant_episodes`, `delete_episodic_memories`; imports `embed` from `db.memory_store`.
- `db/memory_store.py` (READ — do not modify) — `embed` (shared embedding, dim-validated).
- `settings.py` (READ) — `EMBED_DIM` (frozen, Epic 3).
- `workers/coach.py`, `workers/memory_writer.py` (DO NOT TOUCH) — Stories 4.3/4.2.
- `tests/test_episodic_store.py` (NEW).

## Tasks & Acceptance

**Execution:**

- [x] **`db/episodic_memory.sql` (new) — table + RPC.** `create extension if not exists vector;` then `create table if not exists episodic_memory ( id uuid primary key default gen_random_uuid(), chat_id text not null, summary text, key_topics text[], embedding vector(768), created_at timestamptz not null default now() );` + `create index if not exists episodic_memory_chat_idx on episodic_memory (chat_id);` + `create or replace function match_episodic_memory(query_embedding vector(768), p_chat_id text, match_count int default 3) returns table (summary text, key_topics text[], similarity float) language sql stable as $$ select summary, key_topics, 1 - (embedding <=> query_embedding) as similarity from episodic_memory where chat_id = p_chat_id order by embedding <=> query_embedding limit match_count $$;`. Header comment: `vector(768)` == `settings.EMBED_DIM` (AD-8, frozen); `p_chat_id` mandatory (AD-4). (AC #1, #2, #5.)
- [x] **`db/episodic_store.py` (new) — save/retrieve/delete.** `from db.memory_store import embed`. `save_episode(sb, chat_id, summary, key_topics) -> None`: `emb = embed(summary)`; `sb.table("episodic_memory").insert({"chat_id": chat_id, "summary": summary, "key_topics": key_topics, "embedding": emb}).execute()`. `retrieve_relevant_episodes(sb, chat_id, query, top_k=3) -> list[dict]`: `qemb = embed(query)`; `res = sb.rpc("match_episodic_memory", {"query_embedding": qemb, "p_chat_id": chat_id, "match_count": top_k}).execute()`; return `[{"summary": r["summary"], "key_topics": r["key_topics"], "similarity": r["similarity"]} for r in (res.data or [])]`. `delete_episodic_memories(sb, chat_id) -> None`: `sb.table("episodic_memory").delete().eq("chat_id", chat_id).execute()`. (AC #3, #4, #6, #7.)
- [x] **`tests/test_episodic_store.py` (new).** With `db.episodic_store.embed` patched + mocked `sb`: (a) `save_episode` embeds the summary and inserts `{chat_id, summary, key_topics, embedding}`. (b) `retrieve_relevant_episodes` calls `sb.rpc("match_episodic_memory", {p_chat_id == chat_id, match_count == 3, ...})` and maps rows to `{summary, key_topics, similarity}`; empty when no rows. (c) isolation: rpc payload always carries `p_chat_id == chat_id`. (d) `delete_episodic_memories` calls `delete().eq("chat_id", chat_id)`. (e) drift guard: parse `vector(N)` from `db/episodic_memory.sql`, assert `N == settings.EMBED_DIM`. (f) schema/RPC: SQL has `episodic_memory`, `key_topics text[]`, `create index ... on episodic_memory (chat_id)`, `function match_episodic_memory`, `where chat_id = p_chat_id`.

**Acceptance mapping:** AC #1 → (e); AC #2 → (f); AC #3 → (a); AC #4 → (b); AC #5 → (f); AC #6 → (c) + (f) (behavioral cross-user isolation needs live DB — manual); AC #7 → (d).

## Design Notes

```python
# db/episodic_store.py
from __future__ import annotations
from db.memory_store import embed  # shared embedding model/dim (AD-8)

def save_episode(sb, chat_id: str, summary: str, key_topics: list[str]) -> None:
    """Append an episode (embedded summary) for this user. Episodes accumulate."""
    emb = embed(summary)
    sb.table("episodic_memory").insert(
        {"chat_id": chat_id, "summary": summary, "key_topics": key_topics, "embedding": emb}
    ).execute()

def retrieve_relevant_episodes(sb, chat_id: str, query: str, top_k: int = 3) -> list[dict]:
    qemb = embed(query)
    res = sb.rpc("match_episodic_memory",
                 {"query_embedding": qemb, "p_chat_id": chat_id, "match_count": top_k}).execute()
    return [{"summary": r["summary"], "key_topics": r["key_topics"], "similarity": r["similarity"]}
            for r in (res.data or [])]

def delete_episodic_memories(sb, chat_id: str) -> None:
    sb.table("episodic_memory").delete().eq("chat_id", chat_id).execute()
```

Notes:
- Reusing `db.memory_store.embed` guarantees both tables share the model + the dim-mismatch guard (AD-8) with no duplicated client. Patch `db.episodic_store.embed` in tests.
- Append-only: no unique constraint (unlike `user_memories`); a plain `chat_id` index suffices for `where chat_id = ...` filtering.
- `key_topics` is Postgres `text[]`; PostgREST accepts a JSON array for both insert and the RPC return.
- `top_k` default 3 (vs 5 for preferences) per NFR-3 — episodes are longer, keep the prompt lean.
- RLS: like `user_memories`, this table has **no RLS** — consistent with the project's current anon-key/no-RLS posture; folded into the same deferred project-wide hardening item (see Story 3.1 disposition), not opened here.

## Verification

**Commands (deterministic, no DB/network):**
- `python3 -m pytest tests/ -q` — all pass incl. new `tests/test_episodic_store.py`.
- `python3 -c "import db.episodic_store"` — imports cleanly.
- `grep -n "vector(768)" db/episodic_memory.sql` — matches EMBED_DIM; `grep -n "p_chat_id" db/episodic_memory.sql` — mandatory + filtered.

**Manual / integration (live Supabase + Ollama):**
- Apply `db/episodic_memory.sql`. Save a couple of episodes for two chat_ids; confirm `retrieve_relevant_episodes` returns only the caller's, ordered by similarity, within the 200ms budget (NFR-3).

## Dev Agent Record

### Agent Model Used

claude-opus-4-8[1m]

### Debug Log References

- No new dependency: `db/episodic_store.py` reuses `db.memory_store.embed` (shared model/dim + dim-mismatch guard, AD-8). No DB/Ollama hit in tests (embed + Supabase mocked).

### Completion Notes List

- `db/episodic_memory.sql` (new): `episodic_memory` table (`vector(768)` == `EMBED_DIM`), `chat_id` index, and `match_episodic_memory(query_embedding, p_chat_id, match_count default 3)` RPC — mandatory `p_chat_id`, `where chat_id = p_chat_id` (AD-4), cosine similarity. Header documents the AD-8 freeze (shared dimension with user_memories).
- `db/episodic_store.py` (new): `save_episode` (append-only insert of embedded summary), `retrieve_relevant_episodes` (RPC, top_k=3, maps `{summary, key_topics, similarity}`), `delete_episodic_memories` (NFR-7). Reuses `embed` from memory_store.
- Append-only by design: episodes accumulate (no upsert/uniqueness, unlike user_memories); a plain `chat_id` index supports the scoped filter.
- chat_id isolation (AD-4/NFR-1): retrieval always passes `p_chat_id == chat_id`; the RPC filters on it — verified deterministically. Full cross-user behavioral isolation needs a live DB (manual).
- Scope respected: no `coach`/`memory_writer` wiring (Stories 4.2/4.3). RLS omitted — same deferred project-wide hardening bucket as `user_memories` (Story 3.1 disposition).

### Review Findings Disposition

> **STANDING DECISION — DB security posture (RLS + grants) is intentionally deferred project-wide.**
> This is a reviewed, accepted trade-off, not an oversight. Reviewers: please read
> before re-raising RLS/grants on any memory-store story (3.1, 3.2, 4.1, …).
>
> **What's deferred:** No RLS and no explicit API grants on the per-user tables
> (`clients`, `progress_logs`, `user_memories`, `episodic_memory`). Isolation is
> enforced in backend code — every query is `chat_id`-scoped (AD-4).
>
> **Why it's an accepted trade-off (calibrated risk = MEDIUM, not urgent):**
> - FitAgent is a **Telegram bot**: the Supabase **anon key lives only on the
>   backend** and is never shipped to end-user devices (unlike a web/mobile
>   Supabase app where the anon key is public). That removes the primary leak path.
> - `.env` is gitignored; only placeholders are committed — the key isn't in the repo.
> - App-code `chat_id` scoping works and is unit-tested, so no cross-user leakage
>   occurs in normal operation.
> - Impact-if-breached is high (health-adjacent PII) but likelihood is low while the
>   anon key stays server-side — hence **medium**, acceptable for the current
>   MVP/trial scale.
>
> **Why not a quick per-table `GRANT` now:** it would be inconsistent (siblings have
> none) and `grant … to anon` **without RLS** would expose every user's rows via the
> public key — making isolation *worse*. Grants and RLS must be decided together.
>
> **When this MUST be fixed:** before any public/production launch or before the anon
> key could be exposed. Planned fix (its own small hardening story, all tables at
> once): move the bot to the **`service_role`** key + `enable row level security`
> with deny-by-default (or `chat_id` policies) + matching grants. An ACCESS/SECURITY
> operator note is in `db/episodic_memory.sql`.

- **[Med] Missing Supabase grants in the migration** — documented (operator note in the SQL), folded into the standing decision above.
- **[Med] RLS deferred** — folded into the standing decision above.

### Verification

- `python3 -m pytest tests/ -q` → **245 passed** (238 prior + 7 new), 0 regressions.
- `python3 -m pytest tests/test_episodic_store.py -q` → **7 passed**.
- `python3 -c "import db.episodic_store"` → clean.
- `grep -n "vector(768)" db/episodic_memory.sql` → matches EMBED_DIM; `grep -n "p_chat_id" ...` → mandatory + filtered.
- `ruff check db/episodic_store.py tests/test_episodic_store.py` → All checks passed.

### File List

- `db/episodic_memory.sql` (new) -- pgvector table + `chat_id` index + `match_episodic_memory` RPC.
- `db/episodic_store.py` (new) -- save_episode / retrieve_relevant_episodes / delete_episodic_memories (reuses memory_store.embed).
- `tests/test_episodic_store.py` (new) -- 7 tests: save insert, retrieve+map, empty, isolation (p_chat_id), delete scope, SQL dim drift-guard, schema/RPC.

## Change Log

- 2026-07-01 -- Story 4.1 implemented (Epic 4 begins): `episodic_memory` pgvector table + `match_episodic_memory` RPC (`db/episodic_memory.sql`) and `db/episodic_store.py` (save/retrieve/delete), reusing the frozen EMBED_DIM/embed (AD-8) with chat_id isolation (AD-4). 7 tests added, full suite green (245 passed).
- 2026-07-01 -- Review: added ACCESS/SECURITY operator note to the migration; grants + RLS coupled and folded into the deferred project-wide DB-security hardening item (no code change; a bare anon grant without RLS would worsen exposure).

## Status

done
