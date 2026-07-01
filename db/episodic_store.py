"""db/episodic_store.py — episodic memory store (Phase 4 / Story 4.1).

Save and retrieve past-event summaries by semantic similarity, chat_id-isolated
(AD-4). Reuses db.memory_store.embed so both memory tables share one embedding
model/dimension (AD-8). Episodes are append-only — each coaching turn adds a row.

Saving after coaching turns (Story 4.2) and coach recall (Story 4.3) build on
this module; nothing here touches the graph or workers.
"""
from __future__ import annotations

from db.memory_store import embed  # shared embedding model/dim (AD-8)


def save_episode(sb, chat_id: str, summary: str, key_topics: list[str]) -> None:
    """Append an episode (embedded summary) for this user. Episodes accumulate;
    there is no upsert or one-per-type merge (unlike user_memories)."""
    emb = embed(summary)
    sb.table("episodic_memory").insert(
        {"chat_id": chat_id, "summary": summary, "key_topics": key_topics, "embedding": emb}
    ).execute()


def retrieve_relevant_episodes(sb, chat_id: str, query: str, top_k: int = 3) -> list[dict]:
    """Return up to top_k episodes most similar to `query`, scoped to chat_id
    (AD-4) via the match_episodic_memory RPC. Each row: {summary, key_topics, similarity}."""
    qemb = embed(query)
    res = sb.rpc(
        "match_episodic_memory",
        {"query_embedding": qemb, "p_chat_id": chat_id, "match_count": top_k},
    ).execute()
    return [
        {"summary": r["summary"], "key_topics": r["key_topics"], "similarity": r["similarity"]}
        for r in (res.data or [])
    ]


def delete_episodic_memories(sb, chat_id: str) -> None:
    """Delete all of a user's episodes (NFR-7 user-data deletion), chat_id-scoped."""
    sb.table("episodic_memory").delete().eq("chat_id", chat_id).execute()
