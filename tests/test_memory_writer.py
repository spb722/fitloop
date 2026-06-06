"""
tests/test_memory_writer.py — comprehensive tests for memory_writer_node.

All LLM calls are mocked. The store is a real InMemoryStore (no mocking needed —
it's lightweight and has no network dependencies).
"""
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest
from langgraph.store.memory import InMemoryStore

from schemas import MemoryItem, MemoryWriteDecision


# ── helpers ──────────────────────────────────────────────────────────────────

def _decision(*items_data: tuple[str, str]) -> MemoryWriteDecision:
    """Build a MemoryWriteDecision with the given (type, value) pairs."""
    items = [
        MemoryItem(type=t, value=v, updated_at="2024-01-01T00:00:00")
        for t, v in items_data
    ]
    return MemoryWriteDecision(items=items)


def _empty_decision() -> MemoryWriteDecision:
    return MemoryWriteDecision(items=[])


def _run(state: dict, decision: MemoryWriteDecision, store: InMemoryStore) -> dict:
    with patch("workers.memory_writer._llm") as mock_llm:
        mock_llm.invoke.return_value = decision
        from workers.memory_writer import memory_writer_node
        return memory_writer_node(state, store=store)


# ── memory write tests ────────────────────────────────────────────────────────

def test_stores_training_pref():
    store = InMemoryStore()
    _run(
        {"chat_id": "u1", "text": "I hate running", "reply": "Got it!"},
        _decision(("training_pref", "hates running")),
        store,
    )
    items = store.search(("u1", "memories"))
    values = {item.key: item.value for item in items}
    assert "training_pref" in values
    assert values["training_pref"]["value"] == "hates running"


def test_stores_nutrition_pref():
    store = InMemoryStore()
    _run(
        {"chat_id": "u1", "text": "I'm vegetarian", "reply": "Noted!"},
        _decision(("nutrition_pref", "is vegetarian")),
        store,
    )
    items = {i.key: i.value for i in store.search(("u1", "memories"))}
    assert "nutrition_pref" in items
    assert "vegetarian" in items["nutrition_pref"]["value"]


def test_stores_coaching_style():
    store = InMemoryStore()
    _run(
        {"chat_id": "u1", "text": "keep replies short please", "reply": "Sure!"},
        _decision(("coaching_style", "prefers short replies")),
        store,
    )
    items = {i.key: i.value for i in store.search(("u1", "memories"))}
    assert "coaching_style" in items


def test_stores_constraint():
    store = InMemoryStore()
    _run(
        {"chat_id": "u1", "text": "my knee flares on heavy squats", "reply": "Understood."},
        _decision(("constraint", "knee flares on heavy squats")),
        store,
    )
    items = {i.key: i.value for i in store.search(("u1", "memories"))}
    assert "constraint" in items
    assert "knee" in items["constraint"]["value"]


def test_stores_context():
    store = InMemoryStore()
    _run(
        {"chat_id": "u1", "text": "I travel a lot for work", "reply": "Noted."},
        _decision(("context", "travels often for work")),
        store,
    )
    items = {i.key: i.value for i in store.search(("u1", "memories"))}
    assert "context" in items


def test_does_not_store_meal_log():
    """LLM should return empty decision for a meal log — memory_writer stores nothing."""
    store = InMemoryStore()
    _run(
        {"chat_id": "u1", "text": "I ate dal today", "reply": "Logged!"},
        _empty_decision(),
        store,
    )
    items = store.search(("u1", "memories"))
    assert len(items) == 0


def test_does_not_store_weight_log():
    store = InMemoryStore()
    _run(
        {"chat_id": "u1", "text": "I weighed 73 kg this morning", "reply": "Logged."},
        _empty_decision(),
        store,
    )
    assert len(store.search(("u1", "memories"))) == 0


def test_updates_not_duplicates():
    """Writing the same type twice should overwrite, not add a second item."""
    store = InMemoryStore()
    _run(
        {"chat_id": "u1", "text": "I hate running", "reply": "Got it."},
        _decision(("training_pref", "hates running")),
        store,
    )
    _run(
        {"chat_id": "u1", "text": "I prefer cycling", "reply": "Good."},
        _decision(("training_pref", "hates running; prefers cycling")),
        store,
    )
    items = store.search(("u1", "memories"))
    training_items = [i for i in items if i.key == "training_pref"]
    assert len(training_items) == 1  # still ONE item
    assert "cycling" in training_items[0].value["value"]  # merged value


def test_memory_writer_returns_empty_dict():
    """memory_writer must not overwrite the reply set by the preceding worker."""
    store = InMemoryStore()
    result = _run(
        {"chat_id": "u1", "text": "I hate running", "reply": "Great insight!"},
        _decision(("training_pref", "hates running")),
        store,
    )
    assert result == {}


def test_skips_when_no_text():
    """If state has no text (e.g. cron turn), memory_writer does nothing."""
    store = InMemoryStore()
    result = _run(
        {"chat_id": "u1", "text": "", "reply": "Check-in message."},
        _empty_decision(),
        store,
    )
    assert result == {}
    assert len(store.search(("u1", "memories"))) == 0


def test_namespace_isolation():
    """User A's memories must never appear under user B's namespace."""
    store = InMemoryStore()
    store.put(
        ("user-a", "memories"), "training_pref",
        {"type": "training_pref", "value": "hates running", "updated_at": "2024-01-01"},
    )
    items_a = store.search(("user-a", "memories"))
    items_b = store.search(("user-b", "memories"))
    assert len(items_a) == 1
    assert len(items_b) == 0


def test_multiple_types_stored_in_one_turn():
    store = InMemoryStore()
    _run(
        {"chat_id": "u1", "text": "I'm vegan and my knee hurts", "reply": "Noted."},
        _decision(
            ("nutrition_pref", "is vegan"),
            ("constraint", "knee pain"),
        ),
        store,
    )
    items = {i.key: i.value for i in store.search(("u1", "memories"))}
    assert "nutrition_pref" in items
    assert "constraint" in items


def test_graph_compiles_with_store(mock_active_user):
    """graph.build_graph() should compile without error and have a store."""
    from graph import build_graph
    g = build_graph()
    assert g is not None
    # store is accessible
    assert g.store is not None


def test_coach_influences_memory_then_coach_sees_it(mock_active_user):
    """
    Integration: write a memory directly to store, then invoke coach via graph.
    Verify the memory appears in the LLM's system message context.
    """
    from graph import build_graph
    from schemas import IntentClassification

    g = build_graph()
    store = g.store

    # Pre-populate a memory for this user
    store.put(
        ("mem-user-1", "memories"), "training_pref",
        {"type": "training_pref", "value": "hates running", "updated_at": "2024-01-01"},
    )

    mock_coach_resp = MagicMock()
    mock_coach_resp.content = "Since you hate running, try cycling."
    mock_mem_decision = MemoryWriteDecision(items=[])

    config = {"configurable": {"thread_id": "mem-user-1"}}
    with patch("entry.classifier._llm") as mock_clf, \
         patch("workers.coach._llm") as mock_coach_llm, \
         patch("workers.memory_writer._llm") as mock_mw_llm:
        mock_clf.invoke.return_value = IntentClassification(intent="coaching")
        mock_coach_llm.invoke.return_value = mock_coach_resp
        mock_mw_llm.invoke.return_value = mock_mem_decision

        result = g.invoke(
            {"chat_id": "mem-user-1", "text": "what cardio should I do?"},
            config=config,
        )

    # Verify the memory was in the coach system prompt
    coach_call_args = mock_coach_llm.invoke.call_args[0][0]
    system_content  = coach_call_args[0].content
    assert "hates running" in system_content

    # Verify graph returned a reply
    assert result["reply"] == "Since you hate running, try cycling."
