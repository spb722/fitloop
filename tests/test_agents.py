"""
tests/test_agents.py — unit tests for the Nutrition and Training tool-calling
agents. The tools are tested directly (via `.func`) with a mocked Supabase
client and an injected config; the LLM/agent loop is not exercised here.
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from schemas import ExerciseSet, FoodItem


def _cfg(chat_id="u1", profile=None):
    return {"configurable": {"chat_id": chat_id, "profile": profile or {}}}


# ── chat_id injection guard ───────────────────────────────────────────────────

def test_chat_id_guard_raises_when_missing():
    from agents.common import chat_id_from_config
    with pytest.raises(ValueError):
        chat_id_from_config({"configurable": {}})
    with pytest.raises(ValueError):
        chat_id_from_config(None)

def test_chat_id_guard_returns_value():
    from agents.common import chat_id_from_config
    assert chat_id_from_config(_cfg("abc")) == "abc"


# ── Nutrition tools ───────────────────────────────────────────────────────────

def test_log_meal_inserts_scoped_by_chat_id():
    from agents.nutrition_agent import log_meal
    sb = MagicMock()
    with patch("agents.nutrition_agent._sb", sb):
        out = log_meal.func(
            foods=[FoodItem(name="roti", quantity="2", calories=200, protein_g=6, carbs_g=40, fat_g=2),
                   FoodItem(name="dal", quantity="1 bowl", calories=180, protein_g=12, carbs_g=20, fat_g=5)],
            meal_label="lunch",
            confidence="high",
            config=_cfg("u1"),
        )
    # Inserted into progress_logs with chat_id scope and code-summed totals.
    sb.table.assert_any_call("progress_logs")
    insert_arg = sb.table.return_value.insert.call_args[0][0]
    assert insert_arg["chat_id"] == "u1"
    assert insert_arg["log_type"] == "meal"
    assert insert_arg["value"]["totals"]["calories"] == 380.0  # 200 + 180, summed by code
    assert "380" in out

def test_update_meal_guards_chat_id():
    from agents.nutrition_agent import update_meal
    sb = MagicMock()
    with patch("agents.nutrition_agent._sb", sb):
        update_meal.func(
            target_log_id="log-9",
            foods=[FoodItem(name="curd", quantity="1 katori", calories=100, protein_g=5, carbs_g=6, fat_g=5)],
            config=_cfg("u1"),
        )
    upd = sb.table.return_value.update.return_value
    upd.eq.assert_any_call("log_id", "log-9")
    upd.eq.return_value.eq.assert_any_call("chat_id", "u1")

def test_get_day_summary_today_totals():
    from agents.nutrition_agent import get_day_summary
    rows = [
        {"log_id": "a", "value": {"meal_label": "breakfast", "foods": [{"name": "eggs"}],
                                   "totals": {"calories": 200, "protein_g": 14, "carbs_g": 2, "fat_g": 14}}},
        {"log_id": "b", "value": {"meal_label": "lunch", "foods": [{"name": "rice"}],
                                   "totals": {"calories": 300, "protein_g": 8, "carbs_g": 60, "fat_g": 1}}},
    ]
    with patch("agents.nutrition_agent._meals_between", return_value=rows):
        out = get_day_summary.func(days_ago=0, config=_cfg("u1", {"target_calories": 2000, "target_protein_g": 150}))
    assert "500" in out                # day calorie total
    assert "eggs" in out and "rice" in out
    assert "today" in out.lower()
    assert "under by 1500" in out      # 500 vs 2000 target

def test_get_day_summary_yesterday_label_and_window():
    from agents import nutrition_agent
    captured = {}
    def _fake_window(profile, days_ago=0):
        captured["days_ago"] = days_ago
        return ("S", "E")
    with patch.object(nutrition_agent, "_day_window", _fake_window), \
         patch("agents.nutrition_agent._meals_between", return_value=[]):
        out = nutrition_agent.get_day_summary.func(days_ago=1, config=_cfg("u1"))
    assert captured["days_ago"] == 1            # code computed YESTERDAY's window
    assert "yesterday" in out.lower()

def test_get_meal_history_per_day_lines():
    from agents.nutrition_agent import get_meal_history
    day_rows = [{"log_id": "x", "value": {"totals": {"calories": 700, "protein_g": 40}}}]
    with patch("agents.nutrition_agent._meals_between", return_value=day_rows):
        out = get_meal_history.func(days_back=3, config=_cfg("u1"))
    assert "Last 3 days" in out
    assert out.count("kcal") >= 3               # one line per day

def test_get_current_date_anchors_today():
    from agents.nutrition_agent import get_current_date
    out = get_current_date.func(config=_cfg("u1", {"tz_offset_hours": 0}))
    assert "Today is" in out

def test_get_nutrition_targets_reads_profile():
    from agents.nutrition_agent import get_nutrition_targets
    out = get_nutrition_targets.func(config=_cfg("u1", {"target_calories": 2400, "goal": "gain_weight"}))
    assert "2400" in out and "gain_weight" in out


# ── Training: day resolution (pure helpers) ───────────────────────────────────

def _plan(current_day=1, n=3):
    return {"id": "p1", "current_day": current_day,
            "plan_json": {"days": [{"day": i + 1, "focus": f"D{i+1}",
                                    "exercises": [{"name": "Squat", "sets": 5, "reps": 5}]}
                                   for i in range(n)]}}

def test_resolve_today_picks_current_day():
    from agents.training_agent import _resolve_today
    assert _resolve_today(_plan(current_day=2))["day"] == 2

def test_resolve_today_cycles_past_last_day():
    from agents.training_agent import _resolve_today
    # current_day 4 with a 3-day split wraps back to day 1.
    assert _resolve_today(_plan(current_day=4, n=3))["day"] == 1

def test_get_todays_workout_returns_single_day():
    from agents.training_agent import get_todays_workout
    with patch("agents.training_agent._active_plan", return_value=_plan(current_day=2, n=3)):
        out = get_todays_workout.func(config=_cfg("u1"))
    assert "Day 2/3" in out and "Squat" in out

def test_get_todays_workout_no_plan():
    from agents.training_agent import get_todays_workout
    with patch("agents.training_agent._active_plan", return_value=None):
        out = get_todays_workout.func(config=_cfg("u1"))
    assert "NO_ACTIVE_PLAN" in out


# ── Training: log_workout advances the day pointer ────────────────────────────

def test_log_workout_advances_current_day():
    from agents.training_agent import log_workout
    sb = MagicMock()
    with patch("agents.training_agent._sb", sb), \
         patch("agents.training_agent._active_plan", return_value=_plan(current_day=1, n=3)):
        out = log_workout.func(
            exercises=[ExerciseSet(exercise="Bench Press", sets=3, reps=8, weight_kg=80)],
            session_label="push day",
            config=_cfg("u1"),
        )
    # Logged a workout row scoped by chat_id.
    sb.table.assert_any_call("progress_logs")
    # Advanced current_day 1 -> 2.
    sb.table.return_value.update.assert_any_call({"current_day": 2})
    assert "Bench Press" in out

def test_log_workout_cycles_day_pointer():
    from agents.training_agent import log_workout
    sb = MagicMock()
    with patch("agents.training_agent._sb", sb), \
         patch("agents.training_agent._active_plan", return_value=_plan(current_day=3, n=3)):
        log_workout.func(exercises=[ExerciseSet(exercise="Deadlift")], config=_cfg("u1"))
    # Day 3 of 3 wraps back to 1.
    sb.table.return_value.update.assert_any_call({"current_day": 1})


# ── Training: logged-workout history (distinct from the plan) ─────────────────

def test_get_workout_log_one_day():
    from agents.training_agent import get_workout_log
    rows = [{"log_id": "w1", "value": {"session_label": "pull day",
             "exercises": [{"exercise": "Deadlift", "sets": 3, "reps": 5, "weight_kg": 140}]}}]
    with patch("agents.training_agent._workouts_between", return_value=rows):
        out = get_workout_log.func(days_ago=1, config=_cfg("u1"))
    assert "yesterday" in out.lower()
    assert "pull day" in out and "Deadlift" in out

def test_get_workout_log_empty():
    from agents.training_agent import get_workout_log
    with patch("agents.training_agent._workouts_between", return_value=[]):
        out = get_workout_log.func(days_ago=0, config=_cfg("u1"))
    assert "No workout logged today" in out

def test_get_workout_history_lines():
    from agents.training_agent import get_workout_history
    rows = [{"log_id": "w", "value": {"session_label": "legs", "exercises": []}}]
    with patch("agents.training_agent._workouts_between", return_value=rows):
        out = get_workout_history.func(days_back=3, config=_cfg("u1"))
    assert "Last 3 days" in out
    assert out.count("legs") == 3

def test_get_workout_log_accepts_string_offset():
    """Model may send days_ago as a string; tool must coerce, not crash."""
    from agents.training_agent import get_workout_log
    with patch("agents.training_agent._workouts_between", return_value=[]):
        out = get_workout_log.func(days_ago="1", config=_cfg("u1"))
    assert "yesterday" in out.lower()


# ── Training: assign_plan delegates to the existing plan generator ────────────

def test_assign_plan_delegates_to_plan_generator():
    from agents import training_agent
    with patch.object(training_agent, "plan_generator_node",
                      return_value={"reply": "Here's your assigned plan: ...", "stage": "active"}) as pg:
        out = training_agent.assign_plan.func(config=_cfg("u1", {"goal": "gain_weight"}))
    pg.assert_called_once()
    called_state = pg.call_args[0][0]
    assert called_state["chat_id"] == "u1"
    assert "assigned plan" in out


# ── Micros + stage/confirm meal flow ──────────────────────────────────────────

def test_totals_sums_macros_and_present_micros():
    from agents.nutrition_agent import _totals
    foods = [
        FoodItem(name="dal", quantity="1 bowl", calories=180, protein_g=12, carbs_g=20, fat_g=5,
                 fiber_g=4, sodium_mg=300),
        FoodItem(name="roti", quantity="2", calories=200, protein_g=6, carbs_g=40, fat_g=2,
                 fiber_g=3, sodium_mg=200),
    ]
    t = _totals(foods)
    assert t["calories"] == 380 and t["protein_g"] == 18
    assert t["fiber_g"] == 7 and t["sodium_mg"] == 500   # micros summed
    assert "calcium_mg" not in t                          # absent micro omitted

def test_log_meal_medium_logs_directly():
    """Medium/high confidence → logged immediately (low-friction, no confirm)."""
    from agents.nutrition_agent import log_meal
    sb = MagicMock()
    with patch("agents.nutrition_agent._sb", sb):
        out = log_meal.func(
            foods=[FoodItem(name="chicken", quantity="1", calories=300, protein_g=35, carbs_g=0, fat_g=15)],
            meal_label="dinner", confidence="medium", config=_cfg("u1"),
        )
    inserted = sb.table.return_value.insert.call_args[0][0]
    assert inserted["log_type"] == "meal"           # logged outright
    assert "logged" in out.lower() and "dinner" in out.lower()

def test_log_meal_low_confidence_holds_for_confirmation():
    """Low confidence → held as pending_meal, user asked to confirm (code-gated)."""
    from agents.nutrition_agent import log_meal
    sb = MagicMock()
    with patch("agents.nutrition_agent._sb", sb):
        out = log_meal.func(
            foods=[FoodItem(name="mystery curry", quantity="1 bowl", calories=400, protein_g=15, carbs_g=30, fat_g=20)],
            confidence="low", config=_cfg("u1"),
        )
    inserted = sb.table.return_value.insert.call_args[0][0]
    assert inserted["log_type"] == "pending_meal"   # held, NOT logged
    assert "yes" in out.lower()                      # asks user to confirm
    assert "confirm with the user" not in out.lower()  # user-safe, no directive

def test_commit_meal_converts_pending_to_meal():
    from agents.nutrition_agent import commit_meal
    sb = MagicMock()
    pending = {"log_id": "p1", "value": {"foods": [], "totals": {"calories": 600, "protein_g": 40}, "meal_label": None}}
    with patch("agents.nutrition_agent._get_pending", return_value=pending), \
         patch("agents.nutrition_agent._sb", sb):
        out = commit_meal.func(meal_label="dinner", config=_cfg("u1"))
    upd = sb.table.return_value.update.call_args[0][0]
    assert upd["log_type"] == "meal"               # pending promoted to a real meal
    assert upd["value"]["meal_label"] == "dinner"  # label applied at commit
    assert "dinner" in out.lower()

def test_commit_meal_nothing_staged():
    from agents.nutrition_agent import commit_meal
    with patch("agents.nutrition_agent._get_pending", return_value=None):
        out = commit_meal.func(config=_cfg("u1"))
    assert "nothing is staged" in out.lower()

def test_node_parks_when_meal_staged():
    """If a meal is staged, the node sets awaiting_meal_confirm so triage parks."""
    import agents.nutrition_agent as na
    from langchain_core.messages import AIMessage
    fake_agent = MagicMock()
    fake_agent.invoke.return_value = {"messages": [AIMessage(content="Was this lunch or dinner?")]}
    with patch.object(na, "nutrition_agent", fake_agent), \
         patch.object(na, "has_pending_meal", return_value=True):
        out = na.nutrition_agent_node({"chat_id": "u1", "text": "", "image_b64": "abc"})
    assert out["stage"] == "awaiting_meal_confirm"

def test_node_active_when_no_pending():
    import agents.nutrition_agent as na
    from langchain_core.messages import AIMessage
    fake_agent = MagicMock()
    fake_agent.invoke.return_value = {"messages": [AIMessage(content="Logged it.")]}
    with patch.object(na, "nutrition_agent", fake_agent), \
         patch.object(na, "has_pending_meal", return_value=False):
        out = na.nutrition_agent_node({"chat_id": "u1", "text": "2 rotis"})
    assert out["stage"] == "active"


# ── final_reply safeguard (model refusal after a successful tool) ─────────────

def test_final_reply_falls_back_to_tool_output_on_refusal():
    from agents.common import final_reply
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
    msgs = [
        HumanMessage(content="make me a plan"),
        AIMessage(content="", tool_calls=[]),
        ToolMessage(content="Assigned: Upper/Lower 4-day split.", tool_call_id="t1"),
        AIMessage(content="I can't help with that."),  # bad final summary
    ]
    assert final_reply(msgs) == "Assigned: Upper/Lower 4-day split."

def test_final_reply_keeps_good_model_text():
    from agents.common import final_reply
    from langchain_core.messages import AIMessage, ToolMessage
    msgs = [
        ToolMessage(content="Day 2/3 – Pull: Deadlift 3x5", tool_call_id="t1"),
        AIMessage(content="Today is Day 2 (Pull): Deadlift 3x5. Let's go!"),
    ]
    assert "Let's go" in final_reply(msgs)

def test_final_reply_no_tool_keeps_text():
    from agents.common import final_reply
    from langchain_core.messages import AIMessage
    assert final_reply([AIMessage(content="I can't do that.")]) == "I can't do that."


# ── Routing remap ─────────────────────────────────────────────────────────────

def test_classifier_routes_to_agents():
    from entry.classifier import route_after_classifier
    assert route_after_classifier({"intent": "log_meal"}) == "nutrition_agent"
    assert route_after_classifier({"intent": "log_workout"}) == "training_agent"
    assert route_after_classifier({"intent": "plan_change"}) == "training_agent"
    assert route_after_classifier({"intent": "log_weight"}) == "weight_logger"
    assert route_after_classifier({"intent": "coaching"}) == "coach"
