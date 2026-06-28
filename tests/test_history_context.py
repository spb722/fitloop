"""
tests/test_history_context.py — conversation-history wiring.

Covers: user-turn recording, the history converter, the coach reading prior
turns (the "advantage of this workout?" fix), and trim_context being a no-op.
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

from langchain_core.messages import AIMessage, HumanMessage


def test_normalize_records_user_turn():
    from entry.normalize_input import normalize_input_node
    out = normalize_input_node({"chat_id": "u1", "text": "hello"})
    assert out["messages"] == [{"role": "user", "content": "hello"}]

def test_normalize_records_photo_turn():
    from entry.normalize_input import normalize_input_node
    out = normalize_input_node({"chat_id": "u1", "image_b64": "abc"})
    assert out["messages"] == [{"role": "user", "content": "[sent a photo]"}]

def test_normalize_no_message_when_empty():
    from entry.normalize_input import normalize_input_node
    out = normalize_input_node({"chat_id": "u1"})
    assert "messages" not in out


def test_recent_lc_history_converts_and_windows():
    from utils.history import recent_lc_history, HISTORY_WINDOW
    msgs = [{"role": "user", "content": f"m{i}"} for i in range(HISTORY_WINDOW + 5)]
    out = recent_lc_history(msgs)
    assert len(out) == HISTORY_WINDOW
    assert all(isinstance(m, HumanMessage) for m in out)

def test_recent_lc_history_roles_and_exclude_last():
    from utils.history import recent_lc_history
    msgs = [
        {"role": "user", "content": "what's my workout today?"},
        {"role": "assistant", "content": "Day 1/5 – Push: Bench Press 4x6-10"},
        {"role": "user", "content": "advantage of this workout?"},  # current turn
    ]
    out = recent_lc_history(msgs, exclude_last=True)
    assert len(out) == 2
    assert isinstance(out[0], HumanMessage)
    assert isinstance(out[1], AIMessage)
    assert "Bench Press" in out[1].content


def test_coach_sees_prior_workout_turn():
    """The fix: coach receives the previously shown workout as history, so
    'advantage of this workout?' is resolvable instead of asking the user."""
    from workers.coach import coach_node

    store = MagicMock()
    store.search.return_value = []  # no long-term memories

    state = {
        "chat_id": "u1",
        "text": "Can you tell me the advantage of this workout?",
        "profile": {"name": "Sam", "goal": "gain_weight"},
        "messages": [
            {"role": "user", "content": "what is my workout for today?"},
            {"role": "assistant", "content": "Day 1/5 – Push: Bench Press 4x6-10; Incline Press 4x8-12"},
            {"role": "user", "content": "Can you tell me the advantage of this workout?"},
        ],
    }

    fake_llm = MagicMock()
    fake_llm.invoke.return_value = AIMessage(content="This push session emphasises chest and triceps hypertrophy...")

    with patch("workers.coach._llm", fake_llm):
        result = coach_node(state, store=store)

    # The LLM call must include the prior assistant turn (the shown workout).
    sent_messages = fake_llm.invoke.call_args[0][0]
    joined = " ".join(getattr(m, "content", "") for m in sent_messages)
    assert "Bench Press" in joined, "coach did not receive the prior workout as context"
    # And the coach records its own reply for the next turn.
    assert result["messages"][-1]["role"] == "assistant"


def test_trim_context_is_noop():
    """trim_context must not return `messages` (additive reducer would duplicate)."""
    from graph import trim_context_node
    out = trim_context_node({"messages": [{"role": "user", "content": "x"}] * 50})
    assert "messages" not in out
