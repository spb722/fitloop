"""
live_agent_check.py — LIVE smoke test of the two tool-calling agents.

Uses the REAL Groq LLM (key from .env) but MOCKS the database, so we test the
one thing that matters: does the agent reason about the message and call the
RIGHT tool (with sane args)? The original bug was "what's my workout today?"
triggering plan creation — scenario T1 below is the regression guard.

Run:  python live_agent_check.py
"""
from __future__ import annotations

import sys
from unittest.mock import MagicMock, patch

from dotenv import load_dotenv

load_dotenv()  # real GROQ_API_KEY

PROFILE = {
    "name": "Sam", "goal": "gain_weight", "level": "intermediate",
    "training_days": 3, "equipment": ["full_gym"],
    "target_calories": 2800, "target_protein_g": 170,
    "target_fat_g": 80, "target_carbs_g": 330, "dietary_pref": "no_restriction",
}

# A 3-day plan; user is currently on day 2.
PLAN = {
    "id": "plan-1", "current_day": 2,
    "plan_json": {"days": [
        {"day": 1, "focus": "Push", "exercises": [{"name": "Bench Press", "sets": 4, "reps": 8}]},
        {"day": 2, "focus": "Pull",  "exercises": [{"name": "Deadlift", "sets": 3, "reps": 5},
                                                     {"name": "Pull-up", "sets": 3, "reps": 10}]},
        {"day": 3, "focus": "Legs",  "exercises": [{"name": "Squat", "sets": 5, "reps": 5}]},
    ]},
}

TODAYS_MEALS = [
    {"log_id": "meal-abc", "value": {"meal_label": "lunch",
        "foods": [{"name": "roti"}, {"name": "dal"}],
        "totals": {"calories": 560, "protein_g": 22}}},
]


def _tool_calls(messages) -> list[tuple[str, dict]]:
    calls = []
    for m in messages:
        for tc in (getattr(m, "tool_calls", None) or []):
            calls.append((tc["name"], tc.get("args", {})))
    return calls


def _final_text(messages) -> str:
    # Use the SAME reply selection the agent nodes use, so the harness reflects
    # what the user actually receives (incl. the refusal->tool-output fallback).
    from agents.common import final_reply
    return final_reply(messages)


def run_nutrition(label, text, expect_tool):
    from agents.nutrition_agent import nutrition_agent
    from langchain_core.messages import HumanMessage
    cfg = {"configurable": {"chat_id": "live-user", "profile": PROFILE, "thread_id": "live-user"}}
    with patch("agents.nutrition_agent._sb") as sb, \
         patch("agents.nutrition_agent._meals_between", return_value=TODAYS_MEALS):
        sb.table.return_value.insert.return_value.execute.return_value = MagicMock(data=[{}])
        sb.table.return_value.update.return_value.eq.return_value.eq.return_value.execute.return_value = MagicMock(data=[{}])
        res = nutrition_agent.invoke({"messages": [HumanMessage(content=text)]}, config=cfg)
    return _report(label, text, res["messages"], expect_tool)


def run_training(label, text, expect_tool):
    from agents.training_agent import training_agent
    from langchain_core.messages import HumanMessage
    cfg = {"configurable": {"chat_id": "live-user", "profile": PROFILE, "thread_id": "live-user"}}
    logged = [{"log_id": "w1", "value": {"session_label": "pull day",
               "exercises": [{"exercise": "Deadlift", "sets": 3, "reps": 5, "weight_kg": 140}]}}]
    with patch("agents.training_agent._sb") as sb, \
         patch("agents.training_agent._active_plan", return_value=PLAN), \
         patch("agents.training_agent._workouts_between", return_value=logged), \
         patch("agents.training_agent.plan_generator_node",
               return_value={"reply": "Assigned: Upper/Lower 4-day split.", "stage": "active"}):
        sb.table.return_value.insert.return_value.execute.return_value = MagicMock(data=[{}])
        sb.table.return_value.update.return_value.eq.return_value.eq.return_value.execute.return_value = MagicMock(data=[{}])
        res = training_agent.invoke({"messages": [HumanMessage(content=text)]}, config=cfg)
    return _report(label, text, res["messages"], expect_tool)


def _report(label, text, messages, expect_tool):
    calls = _tool_calls(messages)
    called_names = [c[0] for c in calls]
    reply = _final_text(messages)
    if expect_tool is None:
        ok = len(calls) == 0
    else:
        ok = expect_tool in called_names
    # forbidden: a view request must never call assign_plan/log_*
    forbidden = {
        "T1-today": "assign_plan", "T3-show": "assign_plan",
    }.get(label)
    if forbidden and forbidden in called_names:
        ok = False
    print(f"\n{'='*72}\n[{label}]  user: {text!r}")
    print(f"  tools called : {called_names or '(none)'}")
    for n, a in calls:
        print(f"     - {n}({ {k: v for k, v in a.items()} })")
    print(f"  expected tool: {expect_tool!r}" + (f"  | forbidden: {forbidden}" if forbidden else ""))
    print(f"  final reply  : {reply[:240]!r}")
    print(f"  RESULT       : {'PASS ✅' if ok else 'FAIL ❌'}")
    return ok


def main():
    results = []
    # ---- Training (the bug is here) ----
    results.append(run_training("T1-today", "what is my workout for today?", "get_todays_workout"))
    results.append(run_training("T2-create", "make me a new workout plan", "assign_plan"))
    results.append(run_training("T3-show", "show me my whole plan", "get_active_plan"))
    results.append(run_training("T4-log", "did pull day — deadlift 3x5 at 140kg and pull-ups", "log_workout"))
    results.append(run_training("T5-didyesterday", "what workout did I do yesterday?", "get_workout_log"))
    results.append(run_training("T6-didweek", "what workouts did I do last week?", "get_workout_history"))
    # ---- Nutrition ----
    results.append(run_nutrition("N1-log", "I had 2 rotis and dal for lunch", "log_meal"))
    results.append(run_nutrition("N2-view", "what have I eaten today?", "get_day_summary"))
    results.append(run_nutrition("N3-targets", "what are my calorie and protein targets?", "get_nutrition_targets"))
    results.append(run_nutrition("N4-yesterday", "tell me the foods I had yesterday", "get_day_summary"))
    results.append(run_nutrition("N5-week", "how have I been eating this week?", "get_meal_history"))

    passed = sum(results)
    print(f"\n{'='*72}\nTOTAL: {passed}/{len(results)} passed")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
