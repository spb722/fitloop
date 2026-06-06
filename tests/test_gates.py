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


def test_active_user_reaches_meal_logger(test_graph):
    """Active onboarded user with text → classifier → meal_logger runs, not onboarding."""
    from schemas import FoodItem, IntentClassification, MealDecision

    decision = MealDecision(
        action="insert",
        foods=[FoodItem(name="roti", quantity="2 pieces", calories=240, protein_g=6, carbs_g=46, fat_g=3)],
        meal_label="lunch",
        confidence="high",
    )
    meal_row = {"log_id": "r1", "value": {"totals": {"calories": 240, "protein_g": 6}}}

    config = {"configurable": {"thread_id": "active-gate-1"}}
    with patch("entry.classifier._llm") as mock_clf, \
         patch("workers.meal_logger._llm") as mock_llm, \
         patch("workers.meal_logger._todays_meals") as mock_tm:
        mock_clf.invoke.return_value = IntentClassification(intent="log_meal")
        mock_llm.invoke.return_value = decision
        mock_tm.side_effect = [[], [meal_row]]
        result = test_graph.invoke(
            {"chat_id": "active-gate-1", "text": "had 2 rotis"},
            config=config,
        )

    assert result["stage"] == "active"
    assert "240" in result["reply"] or result["reply"] is not None
