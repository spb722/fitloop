"""LangFuse tracing handler factory (Story 2.2).

Strict no-op side-car (AD-10): when tracing is disabled, the factory does no
network or initialization work and returns None / {}. No tracing code path may
raise into the user reply path — construction errors are swallowed and logged.

LangFuse v3+: ``CallbackHandler()`` is parameterless; trace attributes
(session_id, user_id, tags) are attached at invoke time via the run config's
``metadata`` keys. ``langfuse_config`` bundles the handler with that metadata so
callers (Story 2.3) merge one fragment into ``graph.ainvoke(config=...)``.
"""
from __future__ import annotations

import logging

import settings

logger = logging.getLogger(__name__)


def make_langfuse_handler(chat_id: str, run_id: str):
    """Return a LangFuse LangChain ``CallbackHandler``, or ``None`` when tracing
    is off. Never raises into the reply path (AD-10)."""
    if not settings.ENABLE_TRACING:
        return None
    try:
        from langfuse.langchain import CallbackHandler  # lazy: only when enabled
        return CallbackHandler()
    except Exception as exc:  # noqa: BLE001 — tracing must never break the reply path
        logger.warning("LangFuse handler init failed: %s", exc)
        return None


def langfuse_config(chat_id: str, run_id: str) -> dict:
    """Config fragment to merge into ``graph.ainvoke(config=...)``.

    Returns ``{}`` when tracing is off. When on, returns the handler plus the v3
    trace-attribute metadata: ``session_id``/``user_id`` = ``chat_id`` and
    ``run_id`` as a tag.
    """
    handler = make_langfuse_handler(chat_id, run_id)
    if handler is None:
        return {}
    return {
        "callbacks": [handler],
        "metadata": {
            "langfuse_session_id": chat_id,
            "langfuse_user_id": chat_id,
            "langfuse_tags": [run_id],
        },
    }
