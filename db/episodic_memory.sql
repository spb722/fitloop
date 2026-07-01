-- episodic_memory.sql — episodic memory store (Phase 4 / Story 4.1).
-- Summaries of significant coaching interactions, embedded so the coach can
-- recall past events by semantic similarity ("your shoulder issue last month").
--
-- Identity is the Telegram chat_id (text); every query is chat_id-scoped (AD-4).
-- Append-only: each coaching turn adds a new episode (no upsert/uniqueness).
--
-- IMPORTANT (AD-8): `embedding` is vector(768) to match settings.EMBED_DIM —
-- the SAME dimension/model as user_memories. FROZEN once data exists; changing
-- EMBED_DIM requires a full re-embed data migration of BOTH tables, not a
-- settings edit. tests/test_episodic_store.py asserts vector(N) == EMBED_DIM.
--
-- ACCESS / SECURITY (deferred, project-wide — same status as clients /
-- progress_logs / user_memories): this migration does NOT set API grants or RLS.
-- FitAgent connects with the Supabase anon key and relies on backend code to
-- scope every query by chat_id (AD-4). On newer Supabase projects a new table is
-- not auto-exposed, so the app may hit "permission denied" until the project's
-- chosen access rule is applied. The pending DB-security hardening pass must, for
-- ALL per-user tables together: enable RLS + chat_id policies (or move the app to
-- the service_role key) AND set the matching grants. Do NOT `grant ... to anon`
-- without RLS — that exposes every user's episodes via the public key.

create extension if not exists vector;

create table if not exists episodic_memory (
    id          uuid        primary key default gen_random_uuid(),
    chat_id     text        not null,
    summary     text,
    key_topics  text[],
    embedding   vector(768),                       -- == settings.EMBED_DIM (FROZEN, see header)
    created_at  timestamptz not null default now()
);

-- Per-user retrieval (chat_id-scoped; AD-4).
create index if not exists episodic_memory_chat_idx
    on episodic_memory (chat_id);

-- match_episodic_memory — cosine-similarity retrieval.
-- p_chat_id is MANDATORY and filtered (AD-4): the function can never return a
-- row for any chat_id other than the one supplied. `<=>` is pgvector cosine
-- distance; similarity = 1 - distance.
create or replace function match_episodic_memory(
    query_embedding vector(768),
    p_chat_id       text,
    match_count     int default 3
) returns table (summary text, key_topics text[], similarity float)
language sql stable as $$
    select summary, key_topics, 1 - (embedding <=> query_embedding) as similarity
    from episodic_memory
    where chat_id = p_chat_id
    order by embedding <=> query_embedding
    limit match_count
$$;
