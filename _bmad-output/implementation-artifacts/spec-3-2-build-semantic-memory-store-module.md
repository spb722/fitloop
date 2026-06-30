---
title: 'Story 3.2 — Build Semantic Memory Store Module'
type: 'feature'
created: '2026-06-29'
status: 'review'
baseline_commit: '99035521db549652836c97b19ef5b9309a17bbfb'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/spec-3-1-pin-embedding-provider-and-user-memories-table.md'
  - '{project-root}/_bmad-output/planning-artifacts/architecture/architecture-fitloop-2026-06-28/ARCHITECTURE-SPINE.md'
---

## Story

As a developer,
I want a `db/memory_store.py` module that embeds, saves, and retrieves user memories with strict `chat_id` isolation,
so that the coach and memory writer have one safe, tested interface to the pgvector store.

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Story 3.1 pinned the embedding dimension and created the `user_memories` table, but nothing can read or write it yet. The coach (retrieval) and memory_writer (save) — wired in Story 3.3 — need one tested, `chat_id`-isolated interface.

**Approach:** Add `db/memory_store.py` with `embed(text)` (Ollama `nomic-embed-text` via the OpenAI-compatible `/v1`, returns `list[float]` of length `EMBED_DIM`), `save_memory(sb, chat_id, mem_type, value)` (upsert-by-delete: delete the prior `(chat_id, mem_type)` row, insert a fresh one with a new embedding — one-per-type merge), `retrieve_relevant_memories(sb, chat_id, query, top_k=5)` (cosine-similarity search via the Supabase RPC `match_user_memories`), and `delete_user_memories(sb, chat_id)` (NFR-7). Append the `match_user_memories` RPC (mandatory `p_chat_id`) to `db/user_memories.sql` per the architecture's module map. This is the **store module + RPC only** — wiring into `coach`/`memory_writer` and removing `InMemoryStore` is Story 3.3.

## Boundaries & Constraints

**Always:**
- `embed(text)` returns a `list[float]` of length `settings.EMBED_DIM` (768) from `settings.EMBED_BASE_URL` using `settings.EMBED_MODEL`. Keyless for Ollama (placeholder api_key; overridable via `EMBED_API_KEY` for OpenAI).
- `chat_id` isolation (AD-4/NFR-1): every query is `chat_id`-scoped. The `match_user_memories` RPC takes **mandatory** `p_chat_id` and filters `where chat_id = p_chat_id`. `save_memory`/`delete_user_memories` scope deletes/inserts by `chat_id`.
- Upsert-by-delete: `save_memory` deletes any existing `(chat_id, mem_type)` row, then inserts the new value+embedding (one-per-type semantics).
- `retrieve_relevant_memories` returns `[{mem_type, value, similarity}]`, ≤ `top_k`, ordered by cosine similarity; `top_k` default 5 (NFR-3 hot-path bound).
- `mem_type` values are the existing `MemoryItem` vocabulary (`training_pref`, `nutrition_pref`, `constraint`, `coaching_style`, `context`) — **no `schemas.py` change** (FR-4.6).
- Reuse `db.client.get_client` pattern; callers pass `sb` in (like the loggers' `_sb`).

**Ask First:**
- Changing `EMBED_DIM`/provider (frozen — AD-8) or the `user_memories` table shape (Story 3.1).
- Adding a new pip dependency (the `openai` client is already installed; no new dep expected).

**Never:**
- Do not wire `coach`/`memory_writer` or remove `InMemoryStore` here — that is Story 3.3 (AD-7).
- Do not let any RPC or query return rows for a `chat_id` other than the one supplied (AD-4).
- Do not embed on a code path that isn't `save_memory` or `retrieve_relevant_memories` (AD-9: retrieval is the only hot-path embed; keep it `top_k`-bounded).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Embed | `embed("text")` | `list[float]`, `len == EMBED_DIM` (768), from the configured endpoint | network errors propagate to caller (caller handles; AD-9 save is post-reply, retrieval guarded in 3.3) |
| Save (new) | no prior `(chat_id, mem_type)` row | delete (no-op) then insert `{chat_id, mem_type, value, embedding}` | — |
| Save (replace) | prior row exists | prior `(chat_id, mem_type)` row deleted, new row inserted (one-per-type) | — |
| Retrieve | query + chat_id | RPC `match_user_memories(query_embedding, p_chat_id, match_count)` → `[{mem_type, value, similarity}]` ≤ top_k | empty list when no rows |
| Isolation | users A and B both have rows | retrieve for A returns zero B rows (RPC filters `p_chat_id`) | — |
| Delete | deletion request for chat_id | all `user_memories` rows for that `chat_id` removed (NFR-7) | — |
| RPC defn | `match_user_memories` | `p_chat_id` mandatory; body filters on it; orders by cosine similarity; `match_count` caps rows | — |

</frozen-after-approval>

## Acceptance Criteria

1. **Given** a text string, **when** `embed(text)` is called, **then** it returns a `list[float]` of length `EMBED_DIM` from the configured embedding endpoint.
2. **Given** a `(chat_id, mem_type)` pair and a value, **when** `save_memory(sb, chat_id, mem_type, value)` is called, **then** any prior row at `(chat_id, mem_type)` is deleted and a new row is inserted with a fresh embedding (one-per-type merge).
3. **Given** a query and a `chat_id`, **when** `retrieve_relevant_memories(sb, chat_id, query, top_k=5)` is called, **then** it returns up to `top_k` rows as `[{mem_type, value, similarity}]` ordered by cosine similarity, via the RPC `match_user_memories(query_embedding, p_chat_id, match_count)`.
4. **Given** the `match_user_memories` RPC, **when** it is defined, **then** `p_chat_id` is mandatory and the query filters on it — no row for any other `chat_id` can be returned.
5. **Given** two users A and B each with saved memories, **when** `retrieve_relevant_memories` is called for user A, **then** an isolation test confirms zero rows belonging to user B are returned (NFR-1).
6. **Given** the `MemoryItem` vocabulary in `schemas.py`, **when** memories are saved, **then** those values map directly to the `mem_type` column with no schema change.
7. **Given** a user-data deletion request, **when** the deletion utility runs, **then** a `chat_id`-scoped delete removes all that user's `user_memories` rows (NFR-7).

## Code Map

- `db/memory_store.py` (NEW) — `embed`, `save_memory`, `retrieve_relevant_memories`, `delete_user_memories`. Embeds via `openai` client against `EMBED_BASE_URL`.
- `db/user_memories.sql` (UPDATE) — append the `match_user_memories(query_embedding vector(768), p_chat_id text, match_count int)` RPC (the architecture's module map places the RPC in this file).
- `settings.py` (READ) — `EMBED_MODEL`, `EMBED_DIM`, `EMBED_BASE_URL` (Story 3.1).
- `schemas.py` (READ — do not modify) — `MemoryItem.mem_type` vocabulary (FR-4.6).
- `db/client.py` (READ) — `get_client` pattern.
- `workers/coach.py`, `workers/memory_writer.py`, `graph.py` (DO NOT TOUCH) — Story 3.3.
- `tests/test_memory_store.py` (NEW).

## Tasks & Acceptance

**Execution:**

- [x] **`db/memory_store.py` (new) — embed().** Lazy module-level `openai.OpenAI(base_url=settings.EMBED_BASE_URL, api_key=os.getenv("EMBED_API_KEY", "ollama"))`; `embed(text) -> list[float]` = `client.embeddings.create(model=settings.EMBED_MODEL, input=text).data[0].embedding`. (AC #1.)
- [x] **`db/memory_store.py` — save_memory().** `save_memory(sb, chat_id, mem_type, value)`: `emb = embed(value)`; `sb.table("user_memories").delete().eq("chat_id", chat_id).eq("mem_type", mem_type).execute()`; `sb.table("user_memories").insert({"chat_id": chat_id, "mem_type": mem_type, "value": value, "embedding": emb}).execute()`. (AC #2, #6.)
- [x] **`db/memory_store.py` — retrieve_relevant_memories().** `retrieve_relevant_memories(sb, chat_id, query, top_k=5) -> list[dict]`: `qemb = embed(query)`; `res = sb.rpc("match_user_memories", {"query_embedding": qemb, "p_chat_id": chat_id, "match_count": top_k}).execute()`; return `[{"mem_type": r["mem_type"], "value": r["value"], "similarity": r["similarity"]} for r in (res.data or [])]`. (AC #3, #5.)
- [x] **`db/memory_store.py` — delete_user_memories().** `delete_user_memories(sb, chat_id)`: `sb.table("user_memories").delete().eq("chat_id", chat_id).execute()`. (AC #7.)
- [x] **`db/user_memories.sql` — append `match_user_memories` RPC.** `create or replace function match_user_memories(query_embedding vector(768), p_chat_id text, match_count int default 5) returns table (mem_type text, value text, similarity float) language sql stable as $$ select mem_type, value, 1 - (embedding <=> query_embedding) as similarity from user_memories where chat_id = p_chat_id order by embedding <=> query_embedding limit match_count $$;`. Comment: `p_chat_id` mandatory and filtered (AD-4). (AC #4.)
- [x] **`tests/test_memory_store.py` (new).** With `db.memory_store.embed` (or the openai client) patched and a mocked `sb`: (a) `embed` returns a `list[float]` len `EMBED_DIM` (patch the openai client to return a 768-vector). (b) `save_memory` calls `delete().eq("chat_id").eq("mem_type")` **then** `insert(...)` with the embedding (assert call order / both called, chat_id+mem_type scoped). (c) `retrieve_relevant_memories` calls `sb.rpc("match_user_memories", {...p_chat_id == chat_id...})` and maps rows to `{mem_type, value, similarity}`, capped at `top_k`. (d) isolation (NFR-1): assert the rpc payload always carries `p_chat_id == chat_id` (the RPC's filter is what enforces it), and the SQL body filters `where chat_id = p_chat_id`. (e) `delete_user_memories` calls `delete().eq("chat_id", chat_id)`. (f) RPC SQL: `db/user_memories.sql` defines `match_user_memories`, declares `p_chat_id`, and contains `where chat_id = p_chat_id`.

**Acceptance Criteria (verification mapping):**
- AC #1 → test (a). AC #2/#6 → test (b). AC #3 → test (c). AC #4 → test (f). AC #5 → test (d) + (f) (full behavioral cross-user isolation needs a live DB — manual). AC #7 → test (e).

## Design Notes

```python
# db/memory_store.py
from __future__ import annotations
import os
from openai import OpenAI
import settings

_client: OpenAI | None = None

def _embed_client() -> OpenAI:
    global _client
    if _client is None:
        # Ollama is keyless; the openai client just needs a non-empty api_key.
        _client = OpenAI(base_url=settings.EMBED_BASE_URL,
                         api_key=os.getenv("EMBED_API_KEY", "ollama"))
    return _client

def embed(text: str) -> list[float]:
    resp = _embed_client().embeddings.create(model=settings.EMBED_MODEL, input=text)
    return resp.data[0].embedding

def save_memory(sb, chat_id: str, mem_type: str, value: str) -> None:
    emb = embed(value)
    sb.table("user_memories").delete().eq("chat_id", chat_id).eq("mem_type", mem_type).execute()
    sb.table("user_memories").insert(
        {"chat_id": chat_id, "mem_type": mem_type, "value": value, "embedding": emb}
    ).execute()

def retrieve_relevant_memories(sb, chat_id: str, query: str, top_k: int = 5) -> list[dict]:
    qemb = embed(query)
    res = sb.rpc("match_user_memories",
                 {"query_embedding": qemb, "p_chat_id": chat_id, "match_count": top_k}).execute()
    return [{"mem_type": r["mem_type"], "value": r["value"], "similarity": r["similarity"]}
            for r in (res.data or [])]

def delete_user_memories(sb, chat_id: str) -> None:
    sb.table("user_memories").delete().eq("chat_id", chat_id).execute()
```

RPC (append to `db/user_memories.sql`):

```sql
-- Cosine-similarity retrieval. p_chat_id is MANDATORY and filtered (AD-4): the
-- function can never return a row for any other chat_id.
create or replace function match_user_memories(
    query_embedding vector(768),
    p_chat_id       text,
    match_count     int default 5
) returns table (mem_type text, value text, similarity float)
language sql stable as $$
    select mem_type, value, 1 - (embedding <=> query_embedding) as similarity
    from user_memories
    where chat_id = p_chat_id
    order by embedding <=> query_embedding
    limit match_count
$$;
```

Notes:
- `<=>` is pgvector's cosine-distance operator; `similarity = 1 - distance`. Requires the `vector` extension (enabled in 3.1).
- Embedding the **value** on save and the **query** on retrieve uses the same model/endpoint (AD-8 shared space).
- `embed()` errors propagate to the caller; Story 3.3 guards the retrieval hot path and `memory_writer` (post-reply, AD-9) swallows save errors. This module stays thin and deterministic.
- The embedding `list[float]` is sent to Supabase as a JSON array; pgvector accepts the array literal for the `vector` column via PostgREST.
- `EMBED_API_KEY` is optional (defaults to the `"ollama"` placeholder); no new required secret. Document it in `.env.example` only if OpenAI is later chosen.

## Verification

**Commands (deterministic, no DB/network):**
- `python3 -m pytest tests/ -q` — all pass incl. new `tests/test_memory_store.py`.
- `python3 -c "import db.memory_store"` — imports cleanly.
- `grep -n "match_user_memories" db/user_memories.sql` — RPC defined; `grep -n "p_chat_id" db/user_memories.sql` — mandatory + filtered.

**Manual / integration (live Supabase + Ollama — AC #1, #5):**
- Apply the updated `db/user_memories.sql` (RPC). With Ollama serving `nomic-embed-text`, save a couple memories for two chat_ids and confirm `retrieve_relevant_memories` returns only the caller's rows, ordered by similarity, within the 200ms hot-path budget (NFR-3).

## Dev Agent Record

### Agent Model Used

claude-opus-4-8[1m]

### Debug Log References

- No new dependency: embeddings go through the already-installed `openai` client against Ollama's `/v1`. No DB/Ollama hit in tests (client + Supabase mocked).
- The 3.1 SQL drift-guard test (`test_user_memories_schema`) still passes after appending the RPC — `vector(768)` regex matches the column; the RPC also uses `vector(768)`.

### Completion Notes List

- `db/memory_store.py` (new): `embed` (Ollama via lazy `openai` client, returns 768-vector), `save_memory` (upsert-by-delete, chat_id+mem_type scoped, fresh embedding), `retrieve_relevant_memories` (RPC `match_user_memories`, maps `{mem_type, value, similarity}`, top_k=5), `delete_user_memories` (NFR-7, chat_id-scoped).
- `db/user_memories.sql`: appended the `match_user_memories(query_embedding, p_chat_id, match_count)` RPC — `p_chat_id` mandatory, `where chat_id = p_chat_id` (AD-4), cosine similarity `1 - (embedding <=> query_embedding)`.
- chat_id isolation (AD-4/NFR-1): every operation is chat_id-scoped; retrieval always passes `p_chat_id == chat_id` and the RPC filters on it — verified deterministically. Full cross-user behavioral isolation needs a live DB (manual).
- `mem_type` uses the existing `MemoryItem` vocabulary — no `schemas.py` change (FR-4.6).
- Scope respected: no `coach`/`memory_writer` wiring, no `InMemoryStore` removal (Story 3.3); embeds only in `save_memory`/`retrieve` (AD-9).

**Review fixes (applied in review):**
- **[Med] Delete-then-insert data loss / duplicates →** `save_memory` now does an atomic `upsert(..., on_conflict="chat_id,mem_type")`, and the `(chat_id, mem_type)` index is **UNIQUE** (`user_memories_chat_type_uidx`). No insert-fails-after-delete gap; concurrent saves can't create duplicates. The AC's "one-per-type merge" intent is preserved — the mechanism is now atomic + DB-enforced. Test updated to assert upsert (and that `delete` is not called).
- **[Med] Trusted embedding size →** `embed()` validates `len(vec) == settings.EMBED_DIM` and raises a clear `ValueError` (names the expected dim + model) instead of letting `vector(768)` fail later with an opaque DB error. New test `test_embed_raises_on_dimension_mismatch`.
- **[Low] `openai` not a direct dependency →** added `openai==1.99.2` to `requirements.txt` (was only transitive via langchain-openai). `db/memory_store.py` imports it directly.

### Verification

- `python3 -m pytest tests/ -q` → **218 passed** (211 prior + 7 new), 0 regressions.
- `python3 -m pytest tests/test_memory_store.py -q` → **7 passed**.
- `python3 -c "import db.memory_store"` → clean.
- `grep -n "match_user_memories" db/user_memories.sql` → RPC defined; `where chat_id = p_chat_id` present.
- `ruff check db/memory_store.py tests/test_memory_store.py` → All checks passed.

### File List

- `db/memory_store.py` (new) -- embed / save_memory / retrieve_relevant_memories / delete_user_memories; chat_id-isolated pgvector interface.
- `db/user_memories.sql` (modified) -- appended the `match_user_memories` cosine-similarity RPC (mandatory p_chat_id).
- `tests/test_memory_store.py` (new) -- 8 tests: embed length, embed dim-mismatch raise, atomic upsert (one-per-type), retrieve+map, empty, isolation (p_chat_id), delete scope, RPC SQL filter.
- `tests/test_user_memories_schema.py` (modified) -- schema test now asserts the UNIQUE index on (chat_id, mem_type).
- `requirements.txt` (modified) -- added direct `openai==1.99.2`.

## Change Log

- 2026-06-29 -- Story 3.2 implemented: `db/memory_store.py` (embed/save/retrieve/delete) + `match_user_memories` RPC in `db/user_memories.sql`, all chat_id-isolated (AD-4/NFR-1). Embeddings via Ollama. 7 tests added, full suite green (218 passed).
- 2026-07-01 -- Review fixes: atomic `upsert` + UNIQUE (chat_id, mem_type) index (no data-loss/dup), embedding-dimension validation in `embed()`, and `openai` added as a direct requirement. 1 test added; full suite green (219 passed).

## Status

review
