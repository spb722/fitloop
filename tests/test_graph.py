from unittest.mock import MagicMock, patch

from schemas import FoodItem, IntentClassification, MealDecision


def _insert_decision() -> MealDecision:
    return MealDecision(
        action="insert",
        foods=[FoodItem(name="roti", quantity="2 pieces", calories=240.0, protein_g=6.0, carbs_g=46.0, fat_g=3.0)],
        meal_label="lunch",
        confidence="high",
    )


def _refreshed(log_id: str = "r1", calories: float = 240.0, protein_g: float = 6.0) -> list:
    return [{"log_id": log_id, "value": {"totals": {"calories": calories, "protein_g": protein_g}}}]


def _log_meal_intent() -> IntentClassification:
    return IntentClassification(intent="log_meal")


def test_echo_round_trip(test_graph):
    config = {"configurable": {"thread_id": "user-echo"}}
    with patch("entry.classifier._llm") as mock_clf, \
         patch("workers.meal_logger._llm") as mock_llm, \
         patch("workers.meal_logger._todays_meals") as mock_tm:
        mock_clf.invoke.return_value = _log_meal_intent()
        mock_llm.invoke.return_value = _insert_decision()
        mock_tm.side_effect = [[], _refreshed()]
        result = test_graph.invoke({"chat_id": "user-echo", "text": "hello"}, config=config)
    assert result["reply"] is not None
    assert result["stage"] == "active"


def test_state_remembered_second_turn(test_graph):
    config = {"configurable": {"thread_id": "user-mem"}}
    with patch("entry.classifier._llm") as mock_clf, \
         patch("workers.meal_logger._llm") as mock_llm, \
         patch("workers.meal_logger._todays_meals") as mock_tm:
        mock_clf.invoke.return_value = _log_meal_intent()
        mock_llm.invoke.return_value = _insert_decision()
        mock_tm.side_effect = [[], _refreshed("r1"), [], _refreshed("r2")]
        test_graph.invoke({"chat_id": "user-mem", "text": "first"}, config=config)
        test_graph.invoke({"chat_id": "user-mem", "text": "second"}, config=config)
    snapshot = test_graph.get_state(config)
    assert snapshot.values.get("stage") == "active"
    assert snapshot.values.get("chat_id") == "user-mem"


def test_different_thread_ids_isolated(test_graph):
    config_a = {"configurable": {"thread_id": "user-a"}}
    config_b = {"configurable": {"thread_id": "user-b"}}
    with patch("entry.classifier._llm") as mock_clf, \
         patch("workers.meal_logger._llm") as mock_llm, \
         patch("workers.meal_logger._todays_meals") as mock_tm:
        mock_clf.invoke.return_value = _log_meal_intent()
        mock_llm.invoke.return_value = _insert_decision()
        mock_tm.side_effect = [[], _refreshed("a1"), [], _refreshed("b1")]
        test_graph.invoke({"chat_id": "user-a", "text": "hello from a"}, config=config_a)
        test_graph.invoke({"chat_id": "user-b", "text": "hello from b"}, config=config_b)
    snapshot_a = test_graph.get_state(config_a)
    snapshot_b = test_graph.get_state(config_b)
    assert snapshot_a.values.get("chat_id") == "user-a"
    assert snapshot_b.values.get("chat_id") == "user-b"
