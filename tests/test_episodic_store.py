"""Story 4.1 — episodic memory store (db/episodic_store.py).

Deterministic: the shared embedding function is patched and Supabase is a
MagicMock. Episodes are append-only; retrieval + the match_episodic_memory RPC
are chat_id-scoped (AD-4/NFR-1), sharing the frozen EMBED_DIM (AD-8).
"""

from __future__ import annotations

import re
from pathlib import Path
from unittest.mock import MagicMock, patch

import settings

_SQL_PATH = Path(__file__).resolve().parent.parent / "db" / "episodic_memory.sql"


# ── save_episode(): append-only insert (AC #3) ────────────────────────────────

def test_save_episode_embeds_summary_and_inserts():
    import db.episodic_store as es
    sb = MagicMock()
    with patch.object(es, "embed", return_value=[0.1, 0.2, 0.3]) as mock_embed:
        es.save_episode(sb, "u1", "Talked about shoulder pain", ["shoulder", "injury"])

    mock_embed.assert_called_once_with("Talked about shoulder pain")
    insert_arg = sb.table.return_value.insert.call_args[0][0]
    assert insert_arg == {
        "chat_id": "u1",
        "summary": "Talked about shoulder pain",
        "key_topics": ["shoulder", "injury"],
        "embedding": [0.1, 0.2, 0.3],
    }


# ── retrieve_relevant_episodes() (AC #4, #6) ──────────────────────────────────

def test_retrieve_calls_rpc_with_p_chat_id_and_maps_rows():
    import db.episodic_store as es
    sb = MagicMock()
    sb.rpc.return_value.execute.return_value = MagicMock(data=[
        {"summary": "shoulder rehab chat", "key_topics": ["shoulder"], "similarity": 0.88},
    ])
    with patch.object(es, "embed", return_value=[0.1]):
        out = es.retrieve_relevant_episodes(sb, "u1", "how's my shoulder?")

    name, payload = sb.rpc.call_args[0]
    assert name == "match_episodic_memory"
    assert payload["p_chat_id"] == "u1"       # AD-4 scoped
    assert payload["match_count"] == 3        # default top_k
    assert out == [{"summary": "shoulder rehab chat", "key_topics": ["shoulder"], "similarity": 0.88}]


def test_retrieve_returns_empty_when_no_rows():
    import db.episodic_store as es
    sb = MagicMock()
    sb.rpc.return_value.execute.return_value = MagicMock(data=None)
    with patch.object(es, "embed", return_value=[0.0]):
        assert es.retrieve_relevant_episodes(sb, "u1", "q") == []


def test_retrieve_always_scopes_to_requesting_user():
    import db.episodic_store as es
    sb = MagicMock()
    sb.rpc.return_value.execute.return_value = MagicMock(data=[])
    with patch.object(es, "embed", return_value=[0.0]):
        es.retrieve_relevant_episodes(sb, "user-A", "q")
    assert sb.rpc.call_args[0][1]["p_chat_id"] == "user-A"


# ── delete_episodic_memories() (AC #7) ────────────────────────────────────────

def test_delete_episodic_memories_is_chat_id_scoped():
    import db.episodic_store as es
    sb = MagicMock()
    es.delete_episodic_memories(sb, "u1")
    eq = sb.table.return_value.delete.return_value.eq
    eq.assert_called_once_with("chat_id", "u1")
    eq.return_value.execute.assert_called_once()


# ── SQL: dimension drift guard + schema + RPC (AC #1, #2, #5) ─────────────────

def _sql() -> str:
    return _SQL_PATH.read_text().lower()


def test_sql_vector_dim_matches_settings():
    m = re.search(r"vector\(\s*(\d+)\s*\)", _sql())
    assert m and int(m.group(1)) == settings.EMBED_DIM


def test_sql_has_expected_schema_and_rpc():
    sql = _sql()
    assert "create table if not exists episodic_memory" in sql
    assert "chat_id" in sql and "text" in sql
    assert "summary" in sql
    assert "key_topics" in sql and "text[]" in sql
    assert "embedding" in sql and "vector(" in sql
    assert "created_at" in sql and "timestamptz" in sql
    assert re.search(r"on episodic_memory\s*\(chat_id\)", sql)          # index
    assert "function match_episodic_memory" in sql                       # RPC
    assert re.search(r"where\s+chat_id\s*=\s*p_chat_id", sql)            # mandatory filter
