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
def test_graph_routes_text_to_nutrition_agent(test_graph):
    """
    Full graph invoke with a text meal description. A log_meal intent now routes
    classifier -> nutrition_agent (the tool-calling agent). The agent is mocked
    so the test is deterministic and makes no network call. Asserts the reply is
    populated, stage == 'active', and chat_id is injected into the agent config
    (never supplied by the model).
    """
    from langchain_core.messages import AIMessage

    state = {"chat_id": "user-1", "text": "had 2 rotis and dal for lunch"}
    config = {"configurable": {"thread_id": "user-1"}}

    fake_agent = MagicMock()
    fake_agent.invoke.return_value = {
        "messages": [AIMessage(content="Logged 2 rotis and dal ≈ 420 kcal, 18g protein.")]
    }

    with patch("entry.classifier._llm") as mock_clf, \
         patch("agents.nutrition_agent.nutrition_agent", fake_agent):
        mock_clf.invoke.return_value = _log_meal_intent()
        result = test_graph.invoke(state, config=config)

    assert result["reply"] is not None
    assert len(result["reply"]) > 0
    assert result["stage"] == "active"
    fake_agent.invoke.assert_called_once()
    _, kwargs = fake_agent.invoke.call_args
    assert kwargs["config"]["configurable"]["chat_id"] == "user-1"


# ---------------------------------------------------------------------------
# Test 2: agent-native multi-turn. The old `awaiting_meal_confirm` parked-flow
# stage is gone — the nutrition agent clarifies conversationally instead. Across
# two turns on the same thread, both meal messages route to the nutrition agent.
# ---------------------------------------------------------------------------
def test_graph_meal_followup_routes_to_nutrition_agent(test_graph):
    """
    Turn 1: agent asks a clarifying question (returns text, no parked stage).
    Turn 2: same thread_id, agent logs the meal.
    Both turns route to the nutrition agent; stage stays 'active' throughout.
    """
    from langchain_core.messages import AIMessage

    config = {"configurable": {"thread_id": "user-2"}}

    fake_agent = MagicMock()
    fake_agent.invoke.side_effect = [
        {"messages": [AIMessage(content="Was that lunch or a snack?")]},
        {"messages": [AIMessage(content="Logged it ≈ 240 kcal, 6g protein.")]},
    ]

    with patch("entry.classifier._llm") as mock_clf, \
         patch("agents.nutrition_agent.nutrition_agent", fake_agent):
        mock_clf.invoke.return_value = _log_meal_intent()

        result_t1 = test_graph.invoke(
            {"chat_id": "user-2", "text": "I had something earlier"},
            config=config,
        )
        result_t2 = test_graph.invoke(
            {"chat_id": "user-2", "text": "it was a new meal"},
            config=config,
        )

    assert result_t1["reply"] and result_t2["reply"]
    assert result_t1["stage"] == "active"
    assert result_t2["stage"] == "active"
    assert fake_agent.invoke.call_count == 2
