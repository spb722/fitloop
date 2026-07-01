"""
tests/test_meal_logger.py — unit tests for meal_logger_node.

Patching strategy:
  - workers.meal_logger._llm  : mock the module-level LLM singleton
  - workers.meal_logger._todays_meals : mock the helper function directly
  - workers.meal_logger._sb   : mock the module-level Supabase client singleton

All three are bound at import time, so they must be patched at the
workers.meal_logger namespace, not at their origin modules.
"""
from unittest.mock import MagicMock, patch

import pytest

from schemas import FoodItem, MealDecision


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _state(chat_id: str = "user-1", text: str = "I had roti", stage: str = "active") -> dict:
    """Minimal State dict for meal_logger_node."""
    return {
        "chat_id": chat_id,
        "text": text,
        "stage": stage,
        "profile": None,
        "image_b64": None,
        "messages": [],
    }


def _roti_decision(**overrides) -> MealDecision:
    """Base insert decision with one roti food item."""
    kwargs = dict(
        action="insert",
        foods=[
            FoodItem(
                name="roti",
                quantity="2 pieces",
                calories=240,
                protein_g=6,
                carbs_g=46,
                fat_g=3,
            )
        ],
        meal_label="lunch",
        confidence="high",
    )
    kwargs.update(overrides)
    return MealDecision(**kwargs)


def _meal_row(log_id: str, calories: float, protein_g: float) -> dict:
    """Minimal progress_logs row shape that meal_logger_node expects."""
    return {
        "log_id": log_id,
        "value": {
            "totals": {"calories": calories, "protein_g": protein_g},
            "foods": [],
            "meal_label": None,
        },
    }


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_insert_creates_row():
    """Happy-path insert: node inserts a row and reply contains kcal + protein."""
    decision = _roti_decision()
    refreshed = [_meal_row("r1", 240, 6)]

    with (
        patch("workers.meal_logger._llm") as mock_llm,
        patch("workers.meal_logger._todays_meals") as mock_tm,
        patch("workers.meal_logger._sb") as mock_sb,
    ):
        mock_llm.invoke.return_value = decision
        mock_tm.side_effect = [[], refreshed]

        from workers.meal_logger import meal_logger_node

        result = meal_logger_node(_state())

    # DB insert was called exactly once
    mock_sb.table("progress_logs").insert.assert_called_once()

    assert result["stage"] == "active"
    assert "240" in result["reply"], f"Expected '240' in reply: {result['reply']}"
    assert "6" in result["reply"], f"Expected '6' in reply: {result['reply']}"


def test_update_amends_existing_row():
    """Update action calls .update() on the table, never .insert()."""
    existing = _meal_row("meal-1", 240, 6)
    updated = _meal_row("meal-1", 360, 9)

    decision = MealDecision(
        action="update",
        foods=[
            FoodItem(
                name="roti",
                quantity="3 pieces",
                calories=360,
                protein_g=9,
                carbs_g=69,
                fat_g=4.5,
            )
        ],
        meal_label="lunch",
        confidence="high",
        target_log_id="meal-1",
    )

    with (
        patch("workers.meal_logger._llm") as mock_llm,
        patch("workers.meal_logger._todays_meals") as mock_tm,
        patch("workers.meal_logger._sb") as mock_sb,
    ):
        mock_llm.invoke.return_value = decision
        mock_tm.side_effect = [[existing], [updated]]

        from workers.meal_logger import meal_logger_node

        result = meal_logger_node(_state())

    # update was called; insert was NOT called
    mock_sb.table("progress_logs").update.assert_called_once()
    mock_sb.table("progress_logs").insert.assert_not_called()

    assert result["stage"] == "active"


def test_clarify_parks_flow():
    """Clarify action returns awaiting_meal_confirm stage and the clarify question."""
    decision = MealDecision(
        action="clarify",
        foods=[],
        confidence="low",
        clarify_question="New meal or correction?",
    )

    with (
        patch("workers.meal_logger._llm") as mock_llm,
        patch("workers.meal_logger._todays_meals") as mock_tm,
        patch("workers.meal_logger._sb") as mock_sb,
    ):
        mock_llm.invoke.return_value = decision
        # Only first call to _todays_meals happens (no refresh after clarify)
        mock_tm.return_value = []

        from workers.meal_logger import meal_logger_node

        result = meal_logger_node(_state())

    assert result["stage"] == "awaiting_meal_confirm"
    assert result["reply"] == "New meal or correction?"
    assert result["pending"]["created_at"]  # parked payload timestamped (FR-5.2)
    mock_sb.table("progress_logs").insert.assert_not_called()


def test_daily_total_is_recomputed():
    """After an insert the node sums ALL of today's meals for the daily total."""
    existing = _meal_row("m1", 420, 18)
    new_row = _meal_row("m2", 180, 12)

    decision = MealDecision(
        action="insert",
        foods=[
            FoodItem(
                name="dal",
                quantity="1 bowl",
                calories=180,
                protein_g=12,
                carbs_g=28,
                fat_g=4,
            )
        ],
        meal_label="lunch",
        confidence="high",
    )

    with (
        patch("workers.meal_logger._llm") as mock_llm,
        patch("workers.meal_logger._todays_meals") as mock_tm,
        patch("workers.meal_logger._sb"),
    ):
        mock_llm.invoke.return_value = decision
        # First call: context before LLM; second call: refresh after insert
        mock_tm.side_effect = [[existing], [existing, new_row]]

        from workers.meal_logger import meal_logger_node

        result = meal_logger_node(_state(text="I had dal"))

    # 420 + 180 = 600 kcal; 18 + 12 = 30 g protein
    assert "600" in result["reply"], f"Expected '600' in reply: {result['reply']}"
    assert "30" in result["reply"], f"Expected '30' in reply: {result['reply']}"


def test_update_guard_uses_chat_id():
    """The .update() chain must include .eq('chat_id', chat_id) to isolate users."""
    decision = MealDecision(
        action="update",
        foods=[
            FoodItem(
                name="roti",
                quantity="2 pieces",
                calories=240,
                protein_g=6,
                carbs_g=46,
                fat_g=3,
            )
        ],
        meal_label="lunch",
        confidence="high",
        target_log_id="meal-x",
    )

    with (
        patch("workers.meal_logger._llm") as mock_llm,
        patch("workers.meal_logger._todays_meals") as mock_tm,
        patch("workers.meal_logger._sb") as mock_sb,
    ):
        mock_llm.invoke.return_value = decision
        existing = _meal_row("meal-x", 240, 6)
        mock_tm.side_effect = [[existing], [existing]]

        from workers.meal_logger import meal_logger_node

        result = meal_logger_node(_state(chat_id="user-1"))

    # The update chain is: .update(...).eq("log_id", ...).eq("chat_id", ...)
    # The second .eq is called on the return value of the first .eq.
    table_mock = mock_sb.table.return_value
    second_eq = table_mock.update.return_value.eq.return_value.eq
    second_eq.assert_called_with("chat_id", "user-1")


def test_no_insert_on_clarify():
    """Clarify must never write to the database."""
    decision = MealDecision(
        action="clarify",
        foods=[],
        confidence="low",
        clarify_question="Did you mean breakfast or dinner?",
    )

    with (
        patch("workers.meal_logger._llm") as mock_llm,
        patch("workers.meal_logger._todays_meals") as mock_tm,
        patch("workers.meal_logger._sb") as mock_sb,
    ):
        mock_llm.invoke.return_value = decision
        mock_tm.return_value = []

        from workers.meal_logger import meal_logger_node

        meal_logger_node(_state())

    mock_sb.table("progress_logs").insert.assert_not_called()
