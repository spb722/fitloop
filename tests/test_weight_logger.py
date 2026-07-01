"""tests/test_weight_logger.py — unit tests for weight_logger_node."""
from unittest.mock import MagicMock, patch

import pytest

from schemas import WeightDecision


def _decision(**kwargs) -> WeightDecision:
    defaults = {"action": "insert", "weight_kg": 72.5, "unit": "kg", "confidence": "high"}
    defaults.update(kwargs)
    return WeightDecision(**defaults)


def _run(state: dict, decision: WeightDecision) -> dict:
    mock_sb = MagicMock()
    mock_sb.table.return_value.insert.return_value.execute.return_value = MagicMock(data=[])
    mock_sb.table.return_value.update.return_value.eq.return_value.eq.return_value.execute.return_value = MagicMock(data=[])

    with patch("workers.weight_logger._llm") as mock_llm, \
         patch("workers.weight_logger._todays_weight_logs") as mock_logs, \
         patch("workers.weight_logger._sb", mock_sb):
        mock_llm.invoke.return_value = decision
        mock_logs.return_value = []
        from workers.weight_logger import weight_logger_node
        result = weight_logger_node(state)
    return result, mock_sb


def test_weight_insert():
    result, mock_sb = _run({"chat_id": "u1", "text": "73.5 kg"}, _decision(weight_kg=73.5))
    assert result["stage"] == "active"
    assert "73.5" in result["reply"]
    mock_sb.table.return_value.insert.assert_called_once()


def test_weight_update_does_not_insert():
    decision = _decision(action="update", weight_kg=72.0, target_log_id="log-x")
    result, mock_sb = _run({"chat_id": "u1", "text": "actually 72 kg"}, decision)
    assert result["stage"] == "active"
    mock_sb.table.return_value.update.assert_called_once()
    mock_sb.table.return_value.insert.assert_not_called()


def test_weight_clarify_parks_flow():
    decision = _decision(action="clarify", weight_kg=None, clarify_question="Morning or evening weight?")
    result, mock_sb = _run({"chat_id": "u1", "text": "lost some weight"}, decision)
    assert result["stage"] == "awaiting_weight_confirm"
    assert result["reply"] == "Morning or evening weight?"
    assert result["pending"]["created_at"]  # parked payload timestamped (FR-5.2)
    mock_sb.table.return_value.insert.assert_not_called()


def test_weight_lbs_converted_to_kg():
    decision = _decision(weight_kg=160.0, unit="lbs")
    result, _ = _run({"chat_id": "u1", "text": "160 lbs"}, decision)
    # 160 lbs * 0.453592 = 72.57 kg
    assert "72" in result["reply"]


def test_weight_update_scoped_by_chat_id():
    decision = _decision(action="update", weight_kg=74.0, target_log_id="log-y")
    _, mock_sb = _run({"chat_id": "user-99", "text": "correction"}, decision)
    # The update chain: .update(...).eq("log_id", ...).eq("chat_id", "user-99")
    second_eq = mock_sb.table.return_value.update.return_value.eq.return_value.eq
    second_eq.assert_called_with("chat_id", "user-99")
