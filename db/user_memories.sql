-- user_memories.sql — semantic memory store (Phase 3 / Story 3.1).
-- Durable per-user preferences (training style, diet constraints, coaching
-- style, context), embedded for semantic retrieval by the coach.
--
-- Identity is the Telegram chat_id (text); every query is chat_id-scoped (AD-4).
--
-- IMPORTANT (AD-8): `embedding` is vector(768) to match settings.EMBED_DIM
-- (Ollama nomic-embed-text). This dimension is FROZEN once data exists.
-- Changing EMBED_DIM later requires a FULL RE-EMBED DATA MIGRATION of this table
-- (and episodic_memory in Epic 4) — NOT just a settings edit. tests/
-- test_user_memories_schema.py asserts this vector(N) equals settings.EMBED_DIM.

create extension if not exists vector;

create table if not exists user_memories (
    id          uuid        primary key default gen_random_uuid(),
    chat_id     text        not null,
    mem_type    text,                              -- training_pref | nutrition_pref | constraint | coaching_style | context
    value       text,
    embedding   vector(768),                       -- == settings.EMBED_DIM (FROZEN, see header)
    created_at  timestamptz not null default now()
);

-- One memory per (chat_id, mem_type): UNIQUE so save_memory can upsert atomically
-- (no delete-then-insert gap, no concurrent-duplicate rows) and so per-user,
-- per-type lookups stay fast (chat_id-scoped retrieval; AD-4).
create unique index if not exists user_memories_chat_type_uidx
    on user_memories (chat_id, mem_type);

-- match_user_memories (Story 3.2) — cosine-similarity retrieval.
-- p_chat_id is MANDATORY and filtered (AD-4): the function can never return a
-- row for any chat_id other than the one supplied. `<=>` is pgvector cosine
-- distance; similarity = 1 - distance.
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
