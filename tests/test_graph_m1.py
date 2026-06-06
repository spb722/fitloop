"""
test_graph_m1.py — Milestone 1 integration tests.

Calls test_graph.invoke(...) end-to-end: triage → meal_logger → END.
Both _llm and _sb in workers.meal_logger are mocked so no real Gemini or
Supabase calls are made.
"""
from __future__ import annotations

import os

from unittest.mock import MagicMock, patch

import pytest

from schemas import FoodItem, IntentClassification, MealDecision


def _log_meal_intent() -> IntentClassification:
    return IntentClassification(intent="log_meal")


# ---------------------------------------------------------------------------
# Helper: build a minimal MealDecision for insert action.
# ---------------------------------------------------------------------------
def _insert_decision(calories: float = 420.0, protein_g: float = 18.0) -> MealDecision:
    return MealDecision(
        action="insert",
        foods=[
            FoodItem(
                name="roti",
                quantity="2 pieces",
                calories=calories * 0.6,
                protein_g=protein_g * 0.5,
                carbs_g=30.0,
                fat_g=4.0,
            ),
            FoodItem(
                name="dal",
                quantity="1 bowl",
                calories=calories * 0.4,
                protein_g=protein_g * 0.5,
                carbs_g=20.0,
                fat_g=2.0,
            ),
        ],
        meal_label="lunch",
        confidence="high",
    )


def _clarify_decision() -> MealDecision:
    return MealDecision(
        action="clarify",
        foods=[],
        meal_label=None,
        confidence="low",
        clarify_question="Was this a new meal or a correction to a meal you already logged today?",
    )


# ---------------------------------------------------------------------------
# Test 1: text input routes all the way through to meal_logger and replies.
# ---------------------------------------------------------------------------
def test_graph_routes_text_to_meal_logger(test_graph):
    """
    Full graph invoke with a text meal description.
    _llm returns an insert decision; _todays_meals returns empty first, one row second.
    Asserts reply is populated and stage == 'active'.
    """
    state = {"chat_id": "user-1", "text": "had 2 rotis and dal for lunch"}
    config = {"configurable": {"thread_id": "user-1"}}

    insert_dec = _insert_decision(calories=420.0, protein_g=18.0)

    # Refreshed list returned on the second _todays_meals call (after insert).
    refreshed_row = {
        "log_id": "n1",
        "value": {
            "totals": {"calories": 420.0, "protein_g": 18.0},
            "foods": [],
            "meal_label": "lunch",
            "confidence": "high",
        },
    }

    mock_llm = MagicMock()
    mock_llm.invoke.return_value = insert_dec

    mock_sb = MagicMock()
    # insert chain
    mock_sb.table.return_value.insert.return_value.execute.return_value = MagicMock(data=[{}])
    # select chain used by _todays_meals — first call returns [], second returns one row
    select_chain = mock_sb.table.return_value.select.return_value
    eq_chain = select_chain.eq.return_value
    eq_chain.eq.return_value.gte.return_value.lt.return_value.order.return_value.execute.side_effect = [
        MagicMock(data=[]),          # first _todays_meals call (context before LLM)
        MagicMock(data=[refreshed_row]),  # second call (running daily total after insert)
    ]

    with patch("entry.classifier._llm") as mock_clf, \
         patch("workers.meal_logger._llm", mock_llm), \
         patch("workers.meal_logger._sb", mock_sb):
        mock_clf.invoke.return_value = _log_meal_intent()
        result = test_graph.invoke(state, config=config)

    assert result["reply"] is not None
    assert len(result["reply"]) > 0
    assert result["stage"] == "active"


# ---------------------------------------------------------------------------
# Test 2: two-turn flow — clarify parks the conversation; second turn resumes.
# ---------------------------------------------------------------------------
def test_graph_resumes_awaiting_meal_confirm(test_graph):
    """
    Turn 1: LLM returns clarify → stage becomes awaiting_meal_confirm.
    Turn 2: same thread_id, LLM returns insert → stage becomes active.
    The checkpointer restores the parked stage so triage re-routes to meal_logger.
    """
    config = {"configurable": {"thread_id": "user-2"}}

    clarify_dec = _clarify_decision()
    insert_dec = _insert_decision(calories=240.0, protein_g=6.0)

    refreshed_row_t2 = {
        "log_id": "x",
        "value": {
            "totals": {"calories": 240.0, "protein_g": 6.0},
            "foods": [],
            "meal_label": None,
            "confidence": "medium",
        },
    }

    # ---------- Turn 1 ----------
    mock_llm_t1 = MagicMock()
    mock_llm_t1.invoke.return_value = clarify_dec

    mock_sb_t1 = MagicMock()
    select_chain_t1 = mock_sb_t1.table.return_value.select.return_value
    eq_chain_t1 = select_chain_t1.eq.return_value
    eq_chain_t1.eq.return_value.gte.return_value.lt.return_value.order.return_value.execute.return_value = (
        MagicMock(data=[])
    )

    with patch("entry.classifier._llm") as mock_clf_t1, \
         patch("workers.meal_logger._llm", mock_llm_t1), \
         patch("workers.meal_logger._sb", mock_sb_t1):
        mock_clf_t1.invoke.return_value = _log_meal_intent()
        result_t1 = test_graph.invoke(
            {"chat_id": "user-2", "text": "I had something earlier"},
            config=config,
        )

    assert result_t1["stage"] == "awaiting_meal_confirm"

    # ---------- Turn 2 ----------
    mock_llm_t2 = MagicMock()
    mock_llm_t2.invoke.return_value = insert_dec

    mock_sb_t2 = MagicMock()
    mock_sb_t2.table.return_value.insert.return_value.execute.return_value = MagicMock(data=[{}])
    select_chain_t2 = mock_sb_t2.table.return_value.select.return_value
    eq_chain_t2 = select_chain_t2.eq.return_value
    eq_chain_t2.eq.return_value.gte.return_value.lt.return_value.order.return_value.execute.side_effect = [
        MagicMock(data=[]),               # first _todays_meals call (context before LLM)
        MagicMock(data=[refreshed_row_t2]),  # second call (daily total after insert)
    ]

    with patch("workers.meal_logger._llm", mock_llm_t2), \
         patch("workers.meal_logger._sb", mock_sb_t2):
        # Pass only chat_id + text; the checkpointer restores stage from turn 1.
        result_t2 = test_graph.invoke(
            {"chat_id": "user-2", "text": "it was a new meal"},
            config=config,
        )

    assert result_t2["stage"] == "active"
