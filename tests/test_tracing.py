"""Story 2.2 — LangFuse tracing handler factory (utils/tracing.py).

AD-10 strict no-op: when tracing is off, the factory does nothing and returns
None / {}; when on, it returns a CallbackHandler and a config fragment carrying
session_id/user_id/tags via the v3 metadata mechanism. No tracing path may raise.
"""

from __future__ import annotations

import logging
from unittest.mock import MagicMock, patch


# ── Settings expose the LangFuse config (AC #1) ───────────────────────────────

def test_settings_expose_langfuse_config():
    import settings
    assert hasattr(settings, "LANGFUSE_PUBLIC_KEY")
    assert hasattr(settings, "LANGFUSE_SECRET_KEY")
    assert settings.LANGFUSE_HOST == "https://cloud.langfuse.com"
    # ENABLE_TRACING is derived from the public key
    assert settings.ENABLE_TRACING == bool(settings.LANGFUSE_PUBLIC_KEY)


# ── Tracing OFF: strict no-op (AC #3) ─────────────────────────────────────────

def test_make_handler_returns_none_when_disabled():
    import utils.tracing as tracing
    with patch.object(tracing.settings, "ENABLE_TRACING", False):
        assert tracing.make_langfuse_handler("chat-1", "run-1") is None


def test_langfuse_config_empty_when_disabled():
    import utils.tracing as tracing
    with patch.object(tracing.settings, "ENABLE_TRACING", False):
        assert tracing.langfuse_config("chat-1", "run-1") == {}


# ── Tracing ON: handler + metadata (AC #2) ────────────────────────────────────

def test_make_handler_returns_callback_handler_when_enabled():
    import utils.tracing as tracing
    sentinel = object()
    handler_cls = MagicMock(return_value=sentinel)

    with patch.object(tracing.settings, "ENABLE_TRACING", True), \
         patch("langfuse.langchain.CallbackHandler", handler_cls):
        result = tracing.make_langfuse_handler("chat-1", "run-1")

    assert result is sentinel
    handler_cls.assert_called_once_with()


def test_langfuse_config_carries_session_user_and_tag_when_enabled():
    import utils.tracing as tracing
    sentinel = object()
    handler_cls = MagicMock(return_value=sentinel)

    with patch.object(tracing.settings, "ENABLE_TRACING", True), \
         patch("langfuse.langchain.CallbackHandler", handler_cls):
        cfg = tracing.langfuse_config("chat-42", "run-xyz")

    assert cfg["callbacks"] == [sentinel]
    meta = cfg["metadata"]
    assert meta["langfuse_session_id"] == "chat-42"
    assert meta["langfuse_user_id"] == "chat-42"
    assert meta["langfuse_tags"] == ["run-xyz"]


# ── Exception safety (AC #4) ──────────────────────────────────────────────────

def test_make_handler_swallows_construction_error(caplog):
    import utils.tracing as tracing
    handler_cls = MagicMock(side_effect=RuntimeError("langfuse boom"))

    with patch.object(tracing.settings, "ENABLE_TRACING", True), \
         patch("langfuse.langchain.CallbackHandler", handler_cls), \
         caplog.at_level(logging.WARNING, logger="utils.tracing"):
        result = tracing.make_langfuse_handler("chat-1", "run-1")

    assert result is None
    assert any("langfuse" in r.getMessage().lower() for r in caplog.records)


def test_langfuse_config_empty_when_handler_errors():
    import utils.tracing as tracing
    handler_cls = MagicMock(side_effect=RuntimeError("boom"))

    with patch.object(tracing.settings, "ENABLE_TRACING", True), \
         patch("langfuse.langchain.CallbackHandler", handler_cls):
        assert tracing.langfuse_config("chat-1", "run-1") == {}
