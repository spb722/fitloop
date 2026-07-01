"""Story 3.2 — semantic memory store (db/memory_store.py).

Deterministic: the embedding client is mocked (no Ollama) and Supabase is a
MagicMock. Guards chat_id isolation (AD-4/NFR-1): retrieval always passes
p_chat_id, and the RPC SQL filters on it; saves/deletes are chat_id-scoped.
"""

from __future__ import annotations

import re
from pathlib import Path
from unittest.mock import MagicMock, patch

import settings

_SQL_PATH = Path(__file__).resolve().parent.parent / "db" / "user_memories.sql"


# ── embed() (AC #1) ───────────────────────────────────────────────────────────

def test_embed_returns_vector_of_embed_dim():
    import db.memory_store as ms
    fake_client = MagicMock()
    fake_client.embeddings.create.return_value = MagicMock(
        data=[MagicMock(embedding=[0.0] * settings.EMBED_DIM)]
    )
    with patch.object(ms, "_client", None), \
         patch.object(ms, "OpenAI", MagicMock(return_value=fake_client)):
        vec = ms.embed("hello")

    assert isinstance(vec, list) and len(vec) == settings.EMBED_DIM
    _args, kwargs = fake_client.embeddings.create.call_args
    assert kwargs["model"] == settings.EMBED_MODEL
    assert kwargs["input"] == "hello"


def test_embed_raises_on_dimension_mismatch():
    import db.memory_store as ms
    fake_client = MagicMock()
    fake_client.embeddings.create.return_value = MagicMock(
        data=[MagicMock(embedding=[0.0] * (settings.EMBED_DIM + 1))]  # wrong size
    )
    with patch.object(ms, "_client", None), \
         patch.object(ms, "OpenAI", MagicMock(return_value=fake_client)):
        try:
            ms.embed("hello")
        except ValueError as exc:
            assert str(settings.EMBED_DIM) in str(exc)
        else:
            raise AssertionError("embed should raise on dimension mismatch")


# ── save_memory(): atomic upsert, one-per-type (AC #2, #6) ─────────────────────

def test_save_memory_upserts_one_per_type():
    import db.memory_store as ms
    sb = MagicMock()
    with patch.object(ms, "embed", return_value=[0.1, 0.2, 0.3]):
        ms.save_memory(sb, "u1", "training_pref", "likes morning workouts")

    # atomic upsert keyed on (chat_id, mem_type) — no delete-then-insert
    sb.table.return_value.delete.assert_not_called()
    args, kwargs = sb.table.return_value.upsert.call_args
    assert args[0] == {
        "chat_id": "u1",
        "mem_type": "training_pref",
        "value": "likes morning workouts",
        "embedding": [0.1, 0.2, 0.3],
    }
    assert kwargs["on_conflict"] == "chat_id,mem_type"
    sb.table.return_value.upsert.return_value.execute.assert_called_once()


# ── retrieve_relevant_memories() (AC #3, #5) ──────────────────────────────────

def test_retrieve_calls_rpc_with_p_chat_id_and_maps_rows():
    import db.memory_store as ms
    sb = MagicMock()
    sb.rpc.return_value.execute.return_value = MagicMock(data=[
        {"mem_type": "training_pref", "value": "mornings", "similarity": 0.91},
        {"mem_type": "nutrition_pref", "value": "vegetarian", "similarity": 0.82},
    ])
    with patch.object(ms, "embed", return_value=[0.1, 0.2]):
        out = ms.retrieve_relevant_memories(sb, "u1", "when do I train?", top_k=5)

    name, payload = sb.rpc.call_args[0]
    assert name == "match_user_memories"
    assert payload["p_chat_id"] == "u1"          # AD-4: always scoped
    assert payload["match_count"] == 5
    assert payload["query_embedding"] == [0.1, 0.2]
    assert out == [
        {"mem_type": "training_pref", "value": "mornings", "similarity": 0.91},
        {"mem_type": "nutrition_pref", "value": "vegetarian", "similarity": 0.82},
    ]


def test_retrieve_returns_empty_when_no_rows():
    import db.memory_store as ms
    sb = MagicMock()
    sb.rpc.return_value.execute.return_value = MagicMock(data=None)
    with patch.object(ms, "embed", return_value=[0.0]):
        assert ms.retrieve_relevant_memories(sb, "u1", "q") == []


def test_retrieve_always_scopes_to_requesting_user():
    """NFR-1: the rpc payload's p_chat_id is exactly the requesting chat_id."""
    import db.memory_store as ms
    sb = MagicMock()
    sb.rpc.return_value.execute.return_value = MagicMock(data=[])
    with patch.object(ms, "embed", return_value=[0.0]):
        ms.retrieve_relevant_memories(sb, "user-A", "q")
    assert sb.rpc.call_args[0][1]["p_chat_id"] == "user-A"


# ── delete_user_memories() (AC #7) ────────────────────────────────────────────

def test_delete_user_memories_is_chat_id_scoped():
    import db.memory_store as ms
    sb = MagicMock()
    ms.delete_user_memories(sb, "u1")
    eq = sb.table.return_value.delete.return_value.eq
    eq.assert_called_once_with("chat_id", "u1")
    eq.return_value.execute.assert_called_once()


# ── list_memories(): merge-context read for memory_writer (Story 3.3) ──────────

def test_list_memories_scoped_and_mapped():
    import db.memory_store as ms
    sb = MagicMock()
    sb.table.return_value.select.return_value.eq.return_value.execute.return_value = MagicMock(
        data=[{"mem_type": "training_pref", "value": "hates running"}]
    )
    out = ms.list_memories(sb, "u1")
    sb.table.return_value.select.return_value.eq.assert_called_once_with("chat_id", "u1")
    assert out == [{"mem_type": "training_pref", "value": "hates running"}]


def test_list_memories_empty():
    import db.memory_store as ms
    sb = MagicMock()
    sb.table.return_value.select.return_value.eq.return_value.execute.return_value = MagicMock(data=None)
    assert ms.list_memories(sb, "u1") == []


# ── match_user_memories RPC SQL (AC #4) ───────────────────────────────────────

def test_rpc_sql_defines_mandatory_p_chat_id_filter():
    sql = _SQL_PATH.read_text().lower()
    assert "function match_user_memories" in sql
    assert "p_chat_id" in sql
    # filters on the supplied chat_id — no cross-user rows
    assert re.search(r"where\s+chat_id\s*=\s*p_chat_id", sql)
