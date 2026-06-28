"""tests/test_gates.py — M2 gate integration tests via graph.invoke."""
from unittest.mock import MagicMock, patch

import pytest


# ── Subscription gate ─────────────────────────────────────────────────────────

def test_expired_user_gets_payment_message(mock_expired_user):
    """Expired trial → payment_required node → reply contains payment info."""
    from graph import build_graph

    g = build_graph()
    config = {"configurable": {"thread_id": "expired-1"}}
    result = g.invoke({"chat_id": "expired-1", "text": "log my meal"}, config=config)

    assert result["reply"] is not None
    assert any(w in result["reply"].lower() for w in ("trial", "subscribe", "₹", "upi", "payment"))


def test_trial_user_is_not_blocked(mock_new_user):
    """New user still in trial → routed to onboarding (not payment_required)."""
    from graph import build_graph

    mock_new_user.table.return_value.update.return_value.eq.return_value.execute.return_value = MagicMock()
    g = build_graph()
    config = {"configurable": {"thread_id": "new-1"}}
    result = g.invoke({"chat_id": "new-1", "text": "hello"}, config=config)

    assert result["stage"] in ("onboarding", "new")
    assert result["reply"] is not None


# ── Profile / onboarding gate ─────────────────────────────────────────────────

def test_new_user_routed_to_onboarding(mock_new_user):
    """Brand-new user (no profile) → onboarding starts regardless of message."""
    from graph import build_graph

    mock_new_user.table.return_value.update.return_value.eq.return_value.execute.return_value = MagicMock()
    g = build_graph()
    config = {"configurable": {"thread_id": "new-2"}}
    result = g.invoke({"chat_id": "new-2", "text": "I had 2 rotis"}, config=config)

    assert result["stage"] == "onboarding"
    assert result["reply"] is not None


def test_active_user_reaches_nutrition_agent(test_graph):
    """Active onboarded user with a meal message → classifier → nutrition_agent
    runs (not onboarding). The agent is mocked so the test is hermetic."""
    from langchain_core.messages import AIMessage
    from schemas import IntentClassification

    fake_agent = MagicMock()
    fake_agent.invoke.return_value = {
        "messages": [AIMessage(content="Logged 2 rotis ≈ 240 kcal, 6g protein.")]
    }

    config = {"configurable": {"thread_id": "active-gate-1"}}
    with patch("entry.classifier._llm") as mock_clf, \
         patch("agents.nutrition_agent.nutrition_agent", fake_agent):
        mock_clf.invoke.return_value = IntentClassification(intent="log_meal")
        result = test_graph.invoke(
            {"chat_id": "active-gate-1", "text": "had 2 rotis"},
            config=config,
        )

    assert result["stage"] == "active"
    assert result["reply"] and "240" in result["reply"]
    fake_agent.invoke.assert_called_once()  # reached the agent, not onboarding
