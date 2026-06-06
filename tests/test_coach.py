"""tests/test_coach.py — unit tests for the coach node."""
from unittest.mock import MagicMock, patch

import pytest
from langgraph.store.memory import InMemoryStore


def test_coach_returns_reply():
    mock_response = MagicMock()
    mock_response.content = "Aim for 1.6–2.2 g of protein per kg of bodyweight per day."

    with patch("workers.coach._llm") as mock_llm:
        mock_llm.invoke.return_value = mock_response
        from workers.coach import coach_node
        result = coach_node(
            {
                "chat_id": "u1",
                "text": "how much protein do I need?",
                "profile": {"name": "Alice", "weight_kg": 65, "goal": "maintain"},
            },
            store=InMemoryStore(),
        )

    assert result["reply"] == "Aim for 1.6–2.2 g of protein per kg of bodyweight per day."


def test_coach_works_without_profile():
    mock_response = MagicMock()
    mock_response.content = "A solid training split depends on your experience level."

    with patch("workers.coach._llm") as mock_llm:
        mock_llm.invoke.return_value = mock_response
        from workers.coach import coach_node
        result = coach_node(
            {"chat_id": "u1", "text": "what split should I do?", "profile": None},
            store=InMemoryStore(),
        )

    assert result["reply"] is not None


def test_coach_preserves_stage():
    mock_response = MagicMock()
    mock_response.content = "Answer."

    with patch("workers.coach._llm") as mock_llm:
        mock_llm.invoke.return_value = mock_response
        from workers.coach import coach_node
        result = coach_node(
            {"chat_id": "u1", "text": "question", "stage": "active"},
            store=InMemoryStore(),
        )

    assert result["stage"] == "active"


def test_coach_loads_memories_from_store():
    """Coach should read existing memories and include them in the prompt."""
    mock_response = MagicMock()
    mock_response.content = "Answer with memory context."

    store = InMemoryStore()
    store.put(
        ("u1", "memories"), "training_pref",
        {"type": "training_pref", "value": "hates running", "updated_at": "2024-01-01T00:00:00"},
    )

    with patch("workers.coach._llm") as mock_llm:
        mock_llm.invoke.return_value = mock_response
        from workers.coach import coach_node
        coach_node(
            {"chat_id": "u1", "text": "what should I do for cardio?", "profile": None},
            store=store,
        )

    # Verify the system message passed to the LLM includes the memory
    call_args = mock_llm.invoke.call_args[0][0]
    system_msg = call_args[0].content
    assert "hates running" in system_msg
    assert "training_pref" in system_msg or "Learned preferences" in system_msg


def test_coach_works_with_empty_store():
    """Coach must work when no memories exist."""
    mock_response = MagicMock()
    mock_response.content = "Generic answer."

    with patch("workers.coach._llm") as mock_llm:
        mock_llm.invoke.return_value = mock_response
        from workers.coach import coach_node
        result = coach_node(
            {"chat_id": "u-new", "text": "hello", "profile": None},
            store=InMemoryStore(),
        )

    assert result["reply"] == "Generic answer."
