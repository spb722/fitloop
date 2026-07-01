"""
tests/test_memory_writer.py — memory_writer_node (pgvector, Story 3.3).

All LLM calls are mocked; save_memory / list_memories are patched so no DB is
touched. memory_writer no longer takes a store — it writes via db/memory_store.
"""
from unittest.mock import MagicMock, patch

from schemas import MemoryItem, MemoryWriteDecision


# ── helpers ──────────────────────────────────────────────────────────────────

def _decision(*items_data: tuple[str, str]) -> MemoryWriteDecision:
    items = [MemoryItem(type=t, value=v, updated_at="2024-01-01T00:00:00") for t, v in items_data]
    return MemoryWriteDecision(items=items)


def _empty_decision() -> MemoryWriteDecision:
    return MemoryWriteDecision(items=[])


def _run(state: dict, decision: MemoryWriteDecision, existing=None):
    """Run memory_writer_node with LLM + memory_store mocked. Returns (result, save_mock)."""
    with patch("workers.memory_writer._llm") as mock_llm, \
         patch("workers.memory_writer.save_memory") as save, \
         patch("workers.memory_writer.list_memories", return_value=existing or []):
        mock_llm.invoke.return_value = decision
        from workers.memory_writer import memory_writer_node
        result = memory_writer_node(state)
    return result, save


def _saved(save_mock) -> dict[str, str]:
    """{mem_type: value} from save_memory(_sb, chat_id, mem_type, value) calls."""
    return {c.args[2]: c.args[3] for c in save_mock.call_args_list}


# ── memory write tests ────────────────────────────────────────────────────────

def test_stores_training_pref():
    _, save = _run(
        {"chat_id": "u1", "text": "I hate running", "reply": "Got it!"},
        _decision(("training_pref", "hates running")),
    )
    save.assert_called_once()
    assert save.call_args.args[1] == "u1"                 # chat_id scoped
    assert _saved(save) == {"training_pref": "hates running"}


def test_stores_nutrition_pref():
    _, save = _run(
        {"chat_id": "u1", "text": "I'm vegetarian", "reply": "Noted!"},
        _decision(("nutrition_pref", "is vegetarian")),
    )
    assert "vegetarian" in _saved(save)["nutrition_pref"]


def test_stores_coaching_style():
    _, save = _run(
        {"chat_id": "u1", "text": "keep replies short please", "reply": "Sure!"},
        _decision(("coaching_style", "prefers short replies")),
    )
    assert "coaching_style" in _saved(save)


def test_stores_constraint():
    _, save = _run(
        {"chat_id": "u1", "text": "my knee flares on heavy squats", "reply": "Understood."},
        _decision(("constraint", "knee flares on heavy squats")),
    )
    assert "knee" in _saved(save)["constraint"]


def test_stores_context():
    _, save = _run(
        {"chat_id": "u1", "text": "I travel a lot for work", "reply": "Noted."},
        _decision(("context", "travels often for work")),
    )
    assert "context" in _saved(save)


def test_does_not_store_meal_log():
    _, save = _run(
        {"chat_id": "u1", "text": "I ate dal today", "reply": "Logged!"},
        _empty_decision(),
    )
    save.assert_not_called()


def test_does_not_store_weight_log():
    _, save = _run(
        {"chat_id": "u1", "text": "I weighed 73 kg this morning", "reply": "Logged."},
        _empty_decision(),
    )
    save.assert_not_called()


def test_saves_merged_value():
    """The LLM merges with existing values; memory_writer saves the merged result.
    One-per-type uniqueness is enforced by the DB (see test_memory_store)."""
    _, save = _run(
        {"chat_id": "u1", "text": "I prefer cycling", "reply": "Good."},
        _decision(("training_pref", "hates running; prefers cycling")),
        existing=[{"mem_type": "training_pref", "value": "hates running"}],
    )
    assert _saved(save) == {"training_pref": "hates running; prefers cycling"}


def test_memory_writer_returns_empty_dict():
    result, _ = _run(
        {"chat_id": "u1", "text": "I hate running", "reply": "Great insight!"},
        _decision(("training_pref", "hates running")),
    )
    assert result == {}


def test_skips_when_no_text():
    result, save = _run(
        {"chat_id": "u1", "text": "", "reply": "Check-in message."},
        _empty_decision(),
    )
    assert result == {}
    save.assert_not_called()


def test_multiple_types_stored_in_one_turn():
    _, save = _run(
        {"chat_id": "u1", "text": "I'm vegan and my knee hurts", "reply": "Noted."},
        _decision(("nutrition_pref", "is vegan"), ("constraint", "knee pain")),
    )
    saved = _saved(save)
    assert "nutrition_pref" in saved and "constraint" in saved


# ── episode saving on coaching turns (Story 4.2) ──────────────────────────────

def _run_ep(state: dict):
    """Run memory_writer with LLM/memory/episode mocked. Returns (result, save_episode_mock)."""
    with patch("workers.memory_writer._llm") as mock_llm, \
         patch("workers.memory_writer.save_memory"), \
         patch("workers.memory_writer.list_memories", return_value=[]), \
         patch("workers.memory_writer.save_episode") as save_ep:
        mock_llm.invoke.return_value = _empty_decision()
        from workers.memory_writer import memory_writer_node
        result = memory_writer_node(state)
    return result, save_ep


def test_saves_episode_on_coaching_intent():
    _, save_ep = _run_ep({
        "chat_id": "u1", "intent": "coaching",
        "text": "how do I recover after leg day?",
        "reply": "Prioritize sleep, protein, and an easy walk.",
    })
    save_ep.assert_called_once()
    args = save_ep.call_args.args
    assert args[1] == "u1"                       # chat_id scoped
    summary, key_topics = args[2], args[3]
    assert "recover after leg day" in summary and "Prioritize sleep" in summary
    assert len(summary) <= 300                   # heuristic bound (AC #2)
    assert key_topics == []                      # MVP: no topic extraction


def test_saves_episode_on_progress_and_checkin_intents():
    for intent in ("progress", "checkin_reply"):
        _, save_ep = _run_ep({"chat_id": "u1", "intent": intent, "text": "down 1kg", "reply": "nice work"})
        save_ep.assert_called_once()


def test_no_episode_on_non_coaching_intent():
    _, save_ep = _run_ep({"chat_id": "u1", "intent": "log_meal", "text": "ate dal", "reply": "logged"})
    save_ep.assert_not_called()


def test_no_episode_when_intent_absent():
    _, save_ep = _run_ep({"chat_id": "u1", "text": "I prefer cycling", "reply": "noted"})
    save_ep.assert_not_called()


def test_episode_summary_truncated_to_300_chars():
    long = "x" * 500
    _, save_ep = _run_ep({"chat_id": "u1", "intent": "coaching", "text": long, "reply": long})
    assert len(save_ep.call_args.args[2]) <= 300


def test_episode_save_failure_is_swallowed(caplog):
    import logging
    with patch("workers.memory_writer._llm") as mock_llm, \
         patch("workers.memory_writer.save_memory"), \
         patch("workers.memory_writer.list_memories", return_value=[]), \
         patch("workers.memory_writer.save_episode", side_effect=RuntimeError("embed down")), \
         caplog.at_level(logging.WARNING, logger="workers.memory_writer"):
        mock_llm.invoke.return_value = _empty_decision()
        from workers.memory_writer import memory_writer_node
        result = memory_writer_node({"chat_id": "u1", "intent": "coaching", "text": "hi", "reply": "hey"})
    assert result == {}                          # reply unaffected (AC #6)
    assert any("episode" in r.getMessage().lower() for r in caplog.records)


def test_coaching_turn_still_returns_empty_dict():
    result, _ = _run_ep({"chat_id": "u1", "intent": "coaching", "text": "q", "reply": "a"})
    assert result == {}


# ── graph-level (AD-7: no store) ──────────────────────────────────────────────

def test_graph_compiles_without_store(mock_active_user):
    """AD-7: build_graph() compiles and no store is attached."""
    from graph import build_graph
    g = build_graph()
    assert g is not None
    assert g.store is None


def test_coach_sees_retrieved_memory_via_graph(mock_active_user):
    """Integration: a persisted pref (mocked pgvector retrieval) reaches the coach prompt."""
    from graph import build_graph
    from schemas import IntentClassification

    g = build_graph()
    memories = [{"mem_type": "training_pref", "value": "hates running", "similarity": 0.9}]

    mock_coach_resp = MagicMock()
    mock_coach_resp.content = "Since you hate running, try cycling."

    config = {"configurable": {"thread_id": "mem-user-1"}}
    with patch("entry.classifier._llm") as mock_clf, \
         patch("workers.coach._llm") as mock_coach_llm, \
         patch("workers.coach.retrieve_relevant_memories", return_value=memories):
        mock_clf.invoke.return_value = IntentClassification(intent="coaching")
        mock_coach_llm.invoke.return_value = mock_coach_resp

        result = g.invoke({"chat_id": "mem-user-1", "text": "what cardio should I do?"}, config=config)

    system_content = mock_coach_llm.invoke.call_args[0][0][0].content
    assert "hates running" in system_content
    assert result["reply"] == "Since you hate running, try cycling."
