"""Story 3.1 — embedding provider pinned + user_memories pgvector migration.

Guards AD-8: the SQL ``vector(N)`` must equal ``settings.EMBED_DIM`` so the
table's vector dimension can never silently drift from the configured model.
"""

from __future__ import annotations

import re
from pathlib import Path

import settings

_SQL_PATH = Path(__file__).resolve().parent.parent / "db" / "user_memories.sql"
_ENV_EXAMPLE = Path(__file__).resolve().parent.parent / ".env.example"


# ── Settings expose the embedding config (AC #1) ──────────────────────────────

def test_settings_pin_embedding_provider():
    assert settings.EMBED_MODEL == "nomic-embed-text"
    assert settings.EMBED_DIM == 768
    assert isinstance(settings.EMBED_DIM, int)
    assert settings.EMBED_BASE_URL  # non-empty


# ── SQL ⇄ EMBED_DIM consistency: the anti-drift guard (AC #2) ──────────────────

def _sql_text() -> str:
    return _SQL_PATH.read_text()


def test_user_memories_sql_dim_matches_settings():
    m = re.search(r"vector\(\s*(\d+)\s*\)", _sql_text())
    assert m, "no vector(N) column declared in db/user_memories.sql"
    assert int(m.group(1)) == settings.EMBED_DIM


# ── Table shape + index present in the migration (AC #3) ──────────────────────

def test_user_memories_sql_has_expected_schema():
    sql = _sql_text().lower()
    assert "create extension if not exists vector" in sql
    assert "create table if not exists user_memories" in sql
    assert "chat_id" in sql and "text" in sql and "not null" in sql
    assert "mem_type" in sql
    assert "value" in sql
    assert "embedding   vector(" in sql or "embedding vector(" in sql
    assert "created_at" in sql and "timestamptz" in sql
    # UNIQUE index on (chat_id, mem_type) — enforces one-per-type + upsert target
    assert "create unique index if not exists" in sql
    assert re.search(r"on user_memories\s*\(chat_id, mem_type\)", sql)


# ── .env.example documents the embedding vars (AC #1) ─────────────────────────

def test_env_example_documents_embedding_vars():
    env = _ENV_EXAMPLE.read_text()
    assert "EMBED_MODEL" in env
    assert "EMBED_DIM" in env
    assert "EMBED_BASE_URL" in env
