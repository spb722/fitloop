"""tests/test_classifier.py — unit tests for the intent classifier node."""
from unittest.mock import patch

import pytest

from schemas import IntentClassification


def _intent(label: str) -> IntentClassification:
    return IntentClassification(intent=label)


def _run(text: str, intent_label: str) -> dict:
    with patch("entry.classifier._llm") as mock_llm:
        mock_llm.invoke.return_value = _intent(intent_label)
        from entry.classifier import classifier_node
        return classifier_node({"chat_id": "u1", "text": text})


def test_classifier_log_meal():
    assert _run("had 2 rotis and dal for lunch", "log_meal")["intent"] == "log_meal"

def test_classifier_log_weight():
    assert _run("weighed 73.5 kg this morning", "log_weight")["intent"] == "log_weight"

def test_classifier_log_workout():
    assert _run("bench 3x8 at 80kg, squat 3x5 at 100kg", "log_workout")["intent"] == "log_workout"

def test_classifier_coaching():
    assert _run("how much protein do I need per day?", "coaching")["intent"] == "coaching"

def test_classifier_plan_change():
    assert _run("I want to switch to a push pull legs split", "plan_change")["intent"] == "plan_change"

def test_classifier_progress():
    assert _run("how much weight have I logged this week?", "progress")["intent"] == "progress"

def test_classifier_checkin_reply():
    assert _run("yeah had a good workout today", "checkin_reply")["intent"] == "checkin_reply"

def test_classifier_red_flag():
    assert _run("I have chest pain during exercise", "red_flag")["intent"] == "red_flag"

def test_classifier_out_of_scope():
    assert _run("what is the capital of France?", "out_of_scope")["intent"] == "out_of_scope"


def test_route_after_classifier_all_intents():
    from entry.classifier import route_after_classifier, _INTENT_ROUTES

    for intent_label, expected_node in _INTENT_ROUTES.items():
        result = route_after_classifier({"intent": intent_label})
        assert result == expected_node, f"Intent '{intent_label}' should route to '{expected_node}'"

def test_route_after_classifier_unknown_intent():
    from entry.classifier import route_after_classifier
    # Unknown or missing intent falls back to out_of_scope
    assert route_after_classifier({"intent": "unknown_label"}) == "out_of_scope"
    assert route_after_classifier({}) == "out_of_scope"
