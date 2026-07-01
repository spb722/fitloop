"""db/memory_store.py — semantic memory store (Phase 3 / Story 3.2).

One safe, chat_id-isolated interface to the `user_memories` pgvector table for
the coach (retrieval) and memory_writer (save), wired in Story 3.3.

Embeddings come from the configured provider (Ollama nomic-embed-text via its
OpenAI-compatible /v1) — see settings.EMBED_*. Every operation is scoped by
chat_id (AD-4); the `match_user_memories` RPC enforces it with a mandatory
`p_chat_id` filter.
"""
from __future__ import annotations

import os

from openai import OpenAI

import settings

_client: OpenAI | None = None


def _embed_client() -> OpenAI:
    """Lazily build the embedding client. Ollama is keyless; the OpenAI client
    only needs a non-empty api_key (override with EMBED_API_KEY for OpenAI)."""
    global _client
    if _client is None:
        _client = OpenAI(
            base_url=settings.EMBED_BASE_URL,
            api_key=os.getenv("EMBED_API_KEY", "ollama"),
        )
    return _client


def embed(text: str) -> list[float]:
    """Embed `text` → a list[float] of length settings.EMBED_DIM.

    Fail loudly if the provider returns the wrong dimension (e.g. a swapped
    model): the vector(EMBED_DIM) column would otherwise reject it later with an
    opaque DB error. Guarding here keeps the dimension contract (AD-8) explicit.
    """
    resp = _embed_client().embeddings.create(model=settings.EMBED_MODEL, input=text)
    vec = resp.data[0].embedding
    if len(vec) != settings.EMBED_DIM:
        raise ValueError(
            f"Embedding dimension mismatch: got {len(vec)}, expected "
            f"{settings.EMBED_DIM} (model={settings.EMBED_MODEL}). "
            "Check EMBED_MODEL/EMBED_DIM — the user_memories table is vector(EMBED_DIM)."
        )
    return vec


def save_memory(sb, chat_id: str, mem_type: str, value: str) -> None:
    """Replace the user's (chat_id, mem_type) memory with a fresh value+embedding.

    Atomic upsert keyed on the unique (chat_id, mem_type) constraint — one row
    per type, no delete-then-insert gap (no data loss on failure) and no
    duplicate rows under concurrent saves.
    """
    emb = embed(value)
    sb.table("user_memories").upsert(
        {"chat_id": chat_id, "mem_type": mem_type, "value": value, "embedding": emb},
        on_conflict="chat_id,mem_type",
    ).execute()


def retrieve_relevant_memories(sb, chat_id: str, query: str, top_k: int = 5) -> list[dict]:
    """Return up to top_k memories most similar to `query`, scoped to chat_id
    (AD-4) via the match_user_memories RPC. Each row: {mem_type, value, similarity}."""
    qemb = embed(query)
    res = sb.rpc(
        "match_user_memories",
        {"query_embedding": qemb, "p_chat_id": chat_id, "match_count": top_k},
    ).execute()
    return [
        {"mem_type": r["mem_type"], "value": r["value"], "similarity": r["similarity"]}
        for r in (res.data or [])
    ]


def list_memories(sb, chat_id: str) -> list[dict]:
    """All of a user's memories as [{mem_type, value}] (chat_id-scoped, not embedded).

    Used by memory_writer to give the LLM existing values for merge context — a
    plain select, off the hot path (memory_writer runs post-reply, AD-9).
    """
    res = sb.table("user_memories").select("mem_type, value").eq("chat_id", chat_id).execute()
    return [{"mem_type": r["mem_type"], "value": r["value"]} for r in (res.data or [])]


def delete_user_memories(sb, chat_id: str) -> None:
    """Delete all of a user's memories (NFR-7 user-data deletion), chat_id-scoped."""
    sb.table("user_memories").delete().eq("chat_id", chat_id).execute()
