"""
tests/test_integration_loggers.py — full-graph integration tests for weight_logger
and workout_logger.

These tests invoke graph.invoke() with a real compiled graph, mocking all external
services (LLM, Supabase). They prove that the correct worker is reached via the
full routing path: load_state → normalize_input → triage → classifier → worker.
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from schemas import ExerciseSet, WeightDecision, WorkoutDecision, IntentClassification


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_active_user_mock(chat_id: str = "test-integration") -> MagicMock:
    """Return a Supabase mock representing an active, onboarded, in-trial user."""
    from datetime import datetime, timedelta, timezone

    future = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
    row = {
        "chat_id": chat_id,
        "subscription_status": "trial",
        "trial_ends_at": future,
        "paid_until": None,
        "stage": "active",
        "profile": {
            "name": "Integration Tester",
            "age": 28,
            "sex": "male",
            "weight_kg": 75.0,
            "height_cm": 175.0,
            "goal": "maintain",
            "training_level": "intermediate",
            "training_days": 3,
            "equipment": "full_gym",
            "dietary_pref": "no_restriction",
            "allergies": "none",
            "medical_conditions": "none",
            "target_calories": 2400,
            "target_protein_g": 150,
            "target_fat_g": 70,
            "target_carbs_g": 260,
        },
        "onboarding_state": None,
    }
    mock = MagicMock()
    (
        mock.table.return_value
        .select.return_value
        .eq.return_value
        .maybe_single.return_value
        .execute.return_value
    ) = MagicMock(data=row)
    mock.table.return_value.insert.return_value.execute.return_value = MagicMock(data=[])
    mock.table.return_value.update.return_value.eq.return_value.execute.return_value = MagicMock(data=[])
    mock.table.return_value.update.return_value.eq.return_value.eq.return_value.execute.return_value = MagicMock(data=[])
    return mock


def _weight_decision(**kwargs) -> WeightDecision:
    defaults = {
        "action": "insert",
        "weight_kg": 72.0,
        "unit": "kg",
        "confidence": "high",
    }
    defaults.update(kwargs)
    return WeightDecision(**defaults)


def _workout_decision(**kwargs) -> WorkoutDecision:
    defaults = {
        "action": "new_session",
        "exercises": [
            ExerciseSet(exercise="Bench Press", sets=3, reps=8, weight_kg=80.0),
        ],
        "session_label": "push day",
        "confidence": "high",
    }
    defaults.update(kwargs)
    return WorkoutDecision(**defaults)


def _initial_state(chat_id: str, text: str) -> dict:
    return {
        "chat_id": chat_id,
        "text": text,
        "messages": [],
    }


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_weight_logger_full_graph_routes_correctly():
    """
    Full-graph: a weight-log message routes through classifier → weight_logger
    and returns a non-empty reply confirming the logged weight.
    """
    chat_id = "integ-weight-1"
    sb_mock = _make_active_user_mock(chat_id)
    classifier_result = IntentClassification(intent="log_weight")
    weight_decision = _weight_decision(weight_kg=72.0)

    with patch("db.client._client", sb_mock), \
         patch("workers.weight_logger._sb", sb_mock), \
         patch("workers.meal_logger._sb", sb_mock), \
         patch("workers.workout_logger._sb", sb_mock), \
         patch("entry.classifier._llm") as mock_classifier_llm, \
         patch("workers.weight_logger._llm") as mock_weight_llm, \
         patch("workers.weight_logger._todays_weight_logs", return_value=[]):

        mock_classifier_llm.invoke.return_value = classifier_result
        mock_weight_llm.invoke.return_value = weight_decision

        from graph import build_graph
        g = build_graph()

        result = g.invoke(
            _initial_state(chat_id, "I weighed 72 kg this morning"),
            config={"configurable": {"thread_id": chat_id}},
        )

    reply = result.get("reply") or ""
    assert reply, "Expected a non-empty reply from weight_logger"
    assert "72" in reply, f"Expected '72' in reply, got: {reply!r}"
    # classifier was called once for this message
    mock_classifier_llm.invoke.assert_called_once()
    # weight LLM was called once
    mock_weight_llm.invoke.assert_called_once()


def test_workout_intent_routes_to_training_agent():
    """
    Full-graph: a workout message (log_workout intent) now routes through
    classifier → training_agent (the tool-calling agent), not workout_logger.
    The agent object is mocked so no live LLM call happens, and we assert
    chat_id is injected into the agent config (never supplied by the model).
    """
    from langchain_core.messages import AIMessage

    chat_id = "integ-workout-1"
    sb_mock = _make_active_user_mock(chat_id)
    classifier_result = IntentClassification(intent="log_workout")

    fake_agent = MagicMock()
    fake_agent.invoke.return_value = {
        "messages": [AIMessage(content="Logged workout (push day): Bench Press.")]
    }

    with patch("db.client._client", sb_mock), \
         patch("entry.classifier._llm") as mock_classifier_llm, \
         patch("agents.training_agent.training_agent", fake_agent):

        mock_classifier_llm.invoke.return_value = classifier_result

        from graph import build_graph
        g = build_graph()

        result = g.invoke(
            _initial_state(chat_id, "bench 3x8 80kg, push day"),
            config={"configurable": {"thread_id": chat_id}},
        )

    reply = result.get("reply") or ""
    assert reply, "Expected a non-empty reply from the training agent"
    assert "workout" in reply.lower() or "Bench Press" in reply
    mock_classifier_llm.invoke.assert_called_once()
    fake_agent.invoke.assert_called_once()
    _, kwargs = fake_agent.invoke.call_args
    assert kwargs["config"]["configurable"]["chat_id"] == chat_id


def test_weight_logger_does_not_route_to_meal_logger():
    """
    Full-graph: with a weight intent, meal_logger node must NOT be invoked.
    Verified by patching meal_logger_node and confirming it was never called.
    """
    chat_id = "integ-weight-no-meal-1"
    sb_mock = _make_active_user_mock(chat_id)
    classifier_result = IntentClassification(intent="log_weight")
    weight_decision = _weight_decision(weight_kg=74.0)

    mock_meal_node = MagicMock(return_value={"reply": "SHOULD NOT BE CALLED"})

    with patch("db.client._client", sb_mock), \
         patch("workers.weight_logger._sb", sb_mock), \
         patch("workers.meal_logger._sb", sb_mock), \
         patch("workers.workout_logger._sb", sb_mock), \
         patch("entry.classifier._llm") as mock_classifier_llm, \
         patch("workers.weight_logger._llm") as mock_weight_llm, \
         patch("workers.weight_logger._todays_weight_logs", return_value=[]), \
         patch("workers.meal_logger.meal_logger_node", mock_meal_node):

        mock_classifier_llm.invoke.return_value = classifier_result
        mock_weight_llm.invoke.return_value = weight_decision

        from graph import build_graph
        g = build_graph()

        result = g.invoke(
            _initial_state(chat_id, "74 kg today"),
            config={"configurable": {"thread_id": chat_id}},
        )

    # meal_logger_node must not have been called
    mock_meal_node.assert_not_called()
    # weight_logger LLM was called (confirming weight_logger ran)
    mock_weight_llm.invoke.assert_called_once()


def test_workout_intent_does_not_route_to_nutrition_agent():
    """
    Full-graph: with a workout intent, the nutrition agent must NOT be invoked.
    """
    from langchain_core.messages import AIMessage

    chat_id = "integ-workout-no-meal-1"
    sb_mock = _make_active_user_mock(chat_id)
    classifier_result = IntentClassification(intent="log_workout")

    fake_training = MagicMock()
    fake_training.invoke.return_value = {"messages": [AIMessage(content="Logged workout.")]}
    fake_nutrition = MagicMock()
    fake_nutrition.invoke.return_value = {"messages": [AIMessage(content="SHOULD NOT BE CALLED")]}

    with patch("db.client._client", sb_mock), \
         patch("entry.classifier._llm") as mock_classifier_llm, \
         patch("agents.training_agent.training_agent", fake_training), \
         patch("agents.nutrition_agent.nutrition_agent", fake_nutrition):

        mock_classifier_llm.invoke.return_value = classifier_result

        from graph import build_graph
        g = build_graph()

        g.invoke(
            _initial_state(chat_id, "did push day, bench 3x8"),
            config={"configurable": {"thread_id": chat_id}},
        )

    fake_nutrition.invoke.assert_not_called()
    fake_training.invoke.assert_called_once()
