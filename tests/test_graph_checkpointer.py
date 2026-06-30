"""Story 1.1 — Postgres checkpointer wiring in graph.py.

Covers the I/O & Edge-Case Matrix from the story spec:
  - Dev/test build → MemorySaver + WARNING (non-persistent).
  - Async build → build_graph_async awaits setup() (when present) and compiles
    with the injected checkpointer.
  - Idempotent setup → setup() may be called repeatedly without error.
  - Production misconfig → ensure_production_persistence() raises SystemExit.
  - Non-prod misconfig → guard is a no-op.
"""

from __future__ import annotations

import asyncio
import logging

import pytest
from langgraph.checkpoint.memory import MemorySaver

import settings
from graph import build_graph, build_graph_async, ensure_production_persistence


class _SetupTrackingSaver(MemorySaver):
    """A MemorySaver that also exposes an async, idempotent setup() so we can
    assert the async builder awaits it — stands in for AsyncPostgresSaver."""

    def __init__(self) -> None:
        super().__init__()
        self.setup_calls = 0

    async def setup(self) -> None:  # idempotent table-creation stand-in
        self.setup_calls += 1


# ── Dev/test build: MemorySaver fallback ──────────────────────────────────────

def test_build_graph_compiles_with_memorysaver():
    g = build_graph()
    assert isinstance(g.checkpointer, MemorySaver)


def test_build_graph_warns_about_non_persistence(caplog):
    with caplog.at_level(logging.WARNING, logger="graph"):
        build_graph()
    assert any(
        "persistent" in r.getMessage().lower() or "memorysaver" in r.getMessage().lower()
        for r in caplog.records
    )


# ── Async build: injected checkpointer + setup() ──────────────────────────────

def test_build_graph_async_awaits_setup_and_compiles():
    cp = _SetupTrackingSaver()
    g = asyncio.run(build_graph_async(cp))
    assert g.checkpointer is cp
    assert cp.setup_calls == 1


def test_build_graph_async_without_setup_skips_gracefully():
    cp = MemorySaver()  # no setup attribute
    g = asyncio.run(build_graph_async(cp))
    assert g.checkpointer is cp


def test_build_graph_async_setup_is_idempotent():
    cp = _SetupTrackingSaver()
    asyncio.run(build_graph_async(cp))
    asyncio.run(build_graph_async(cp))
    assert cp.setup_calls == 2  # both calls succeed, no error


# ── Production persistence guard ──────────────────────────────────────────────

def test_ensure_production_persistence_raises_when_prod_without_db(monkeypatch):
    monkeypatch.setattr(settings, "ENV", "production")
    monkeypatch.setattr(settings, "DATABASE_URL", "")
    with pytest.raises(SystemExit):
        ensure_production_persistence()


def test_ensure_production_persistence_noop_in_dev(monkeypatch):
    monkeypatch.setattr(settings, "ENV", "development")
    monkeypatch.setattr(settings, "DATABASE_URL", "")
    assert ensure_production_persistence() is None


def test_ensure_production_persistence_ok_when_prod_with_db(monkeypatch):
    monkeypatch.setattr(settings, "ENV", "production")
    monkeypatch.setattr(settings, "DATABASE_URL", "postgresql://localhost/db")
    assert ensure_production_persistence() is None
