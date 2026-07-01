"""tests/test_workout_logger.py — unit tests for workout_logger_node."""
from unittest.mock import MagicMock, patch

import pytest

from schemas import ExerciseSet, WorkoutDecision


def _bench_decision(**kwargs) -> WorkoutDecision:
    defaults = {
        "action": "new_session",
        "exercises": [
            ExerciseSet(exercise="Bench Press", sets=3, reps=8, weight_kg=80.0),
            ExerciseSet(exercise="Squat", sets=3, reps=5, weight_kg=100.0),
        ],
        "session_label": "push day",
        "confidence": "high",
    }
    defaults.update(kwargs)
    return WorkoutDecision(**defaults)


def _run(state: dict, decision: WorkoutDecision) -> tuple[dict, MagicMock]:
    mock_sb = MagicMock()
    mock_sb.table.return_value.insert.return_value.execute.return_value = MagicMock(data=[])
    mock_sb.table.return_value.update.return_value.eq.return_value.eq.return_value.execute.return_value = MagicMock(data=[])

    with patch("workers.workout_logger._llm") as mock_llm, \
         patch("workers.workout_logger._todays_workout_logs") as mock_logs, \
         patch("workers.workout_logger._sb", mock_sb):
        mock_llm.invoke.return_value = decision
        mock_logs.return_value = []
        from workers.workout_logger import workout_logger_node
        result = workout_logger_node(state)
    return result, mock_sb


def test_workout_new_session_insert():
    result, mock_sb = _run({"chat_id": "u1", "text": "bench 3x8 80kg squat 3x5 100kg"}, _bench_decision())
    assert result["stage"] == "active"
    assert "Bench Press" in result["reply"] or "push" in result["reply"].lower()
    mock_sb.table.return_value.insert.assert_called_once()


def test_workout_edit_set_does_not_insert():
    decision = _bench_decision(action="edit_set", target_log_id="log-w")
    result, mock_sb = _run({"chat_id": "u1", "text": "actually bench was 90kg"}, decision)
    assert result["stage"] == "active"
    mock_sb.table.return_value.update.assert_called_once()
    mock_sb.table.return_value.insert.assert_not_called()


def test_workout_clarify_parks_flow():
    decision = WorkoutDecision(
        action="clarify",
        exercises=[],
        confidence="low",
        clarify_question="New session or editing today's workout?",
    )
    result, mock_sb = _run({"chat_id": "u1", "text": "did chest"}, decision)
    assert result["stage"] == "awaiting_workout_confirm"
    assert result["reply"] == "New session or editing today's workout?"
    assert result["pending"]["created_at"]  # parked payload timestamped (FR-5.2)
    mock_sb.table.return_value.insert.assert_not_called()


def test_workout_insert_scoped_by_chat_id():
    result, mock_sb = _run({"chat_id": "user-xyz", "text": "bench day"}, _bench_decision())
    # The insert call should include chat_id in the payload
    call_kwargs = mock_sb.table.return_value.insert.call_args[0][0]
    assert call_kwargs["chat_id"] == "user-xyz"
    assert call_kwargs["log_type"] == "workout"
