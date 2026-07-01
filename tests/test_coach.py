"""tests/test_coach.py — unit tests for the coach node (pgvector memory, Story 3.3)."""
from unittest.mock import MagicMock, patch


def test_coach_returns_reply():
    mock_response = MagicMock()
    mock_response.content = "Aim for 1.6–2.2 g of protein per kg of bodyweight per day."

    with patch("workers.coach._llm") as mock_llm, \
         patch("workers.coach.retrieve_relevant_memories", return_value=[]):
        mock_llm.invoke.return_value = mock_response
        from workers.coach import coach_node
        result = coach_node({
            "chat_id": "u1",
            "text": "how much protein do I need?",
            "profile": {"name": "Alice", "weight_kg": 65, "goal": "maintain"},
        })

    assert result["reply"] == "Aim for 1.6–2.2 g of protein per kg of bodyweight per day."


def test_coach_works_without_profile():
    mock_response = MagicMock()
    mock_response.content = "A solid training split depends on your experience level."

    with patch("workers.coach._llm") as mock_llm, \
         patch("workers.coach.retrieve_relevant_memories", return_value=[]):
        mock_llm.invoke.return_value = mock_response
        from workers.coach import coach_node
        result = coach_node({"chat_id": "u1", "text": "what split should I do?", "profile": None})

    assert result["reply"] is not None


def test_coach_preserves_stage():
    mock_response = MagicMock()
    mock_response.content = "Answer."

    with patch("workers.coach._llm") as mock_llm, \
         patch("workers.coach.retrieve_relevant_memories", return_value=[]):
        mock_llm.invoke.return_value = mock_response
        from workers.coach import coach_node
        result = coach_node({"chat_id": "u1", "text": "question", "stage": "active"})

    assert result["stage"] == "active"


def test_coach_injects_retrieved_memories():
    """Coach retrieves relevant memories and includes them in the prompt."""
    mock_response = MagicMock()
    mock_response.content = "Answer with memory context."

    memories = [{"mem_type": "training_pref", "value": "hates running", "similarity": 0.92}]
    with patch("workers.coach._llm") as mock_llm, \
         patch("workers.coach.retrieve_relevant_memories", return_value=memories) as mock_ret:
        mock_llm.invoke.return_value = mock_response
        from workers.coach import coach_node
        coach_node({"chat_id": "u1", "text": "what should I do for cardio?", "profile": None})

    # retrieval scoped + top_k bounded
    args, kwargs = mock_ret.call_args
    assert args[1] == "u1"  # chat_id
    assert kwargs.get("top_k", args[3] if len(args) > 3 else None) == 5

    # the memory reached the system prompt
    system_msg = mock_llm.invoke.call_args[0][0][0].content
    assert "hates running" in system_msg
    assert "training_pref" in system_msg or "Learned preferences" in system_msg


def test_coach_works_with_no_memories():
    mock_response = MagicMock()
    mock_response.content = "Generic answer."

    with patch("workers.coach._llm") as mock_llm, \
         patch("workers.coach.retrieve_relevant_memories", return_value=[]):
        mock_llm.invoke.return_value = mock_response
        from workers.coach import coach_node
        result = coach_node({"chat_id": "u-new", "text": "hello", "profile": None})

    assert result["reply"] == "Generic answer."


def test_coach_survives_retrieval_error():
    """A retrieval failure must not break the reply (hot-path guard)."""
    mock_response = MagicMock()
    mock_response.content = "Still answered."

    with patch("workers.coach._llm") as mock_llm, \
         patch("workers.coach.retrieve_relevant_memories", side_effect=RuntimeError("ollama down")):
        mock_llm.invoke.return_value = mock_response
        from workers.coach import coach_node
        result = coach_node({"chat_id": "u1", "text": "question", "profile": None})

    assert result["reply"] == "Still answered."
