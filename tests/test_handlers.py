"""tests/test_handlers.py — tests for red_flag and out_of_scope handlers."""
import pytest


def test_red_flag_returns_safety_message():
    from workers.red_flag import red_flag_node
    result = red_flag_node({"chat_id": "u1", "text": "I have chest pain", "stage": "active"})
    assert result["reply"] is not None
    assert any(
        w in result["reply"].lower()
        for w in ("doctor", "emergency", "healthcare", "professional", "concern")
    )


def test_red_flag_never_coaches():
    from workers.red_flag import red_flag_node
    result = red_flag_node({"chat_id": "u1", "text": "self harm thoughts"})
    # Must not contain workout or nutrition advice
    reply = result["reply"].lower()
    assert "calories" not in reply
    assert "protein" not in reply
    assert "workout" not in reply


def test_out_of_scope_redirects():
    from workers.out_of_scope import out_of_scope_node
    result = out_of_scope_node({"chat_id": "u1", "text": "what is 2+2?"})
    assert result["reply"] is not None
    assert any(w in result["reply"].lower() for w in ("fitness", "nutrition", "workout"))


def test_out_of_scope_preserves_stage():
    from workers.out_of_scope import out_of_scope_node
    result = out_of_scope_node({"chat_id": "u1", "text": "weather?", "stage": "active"})
    assert result["stage"] == "active"


def test_triage_routes_red_flag_before_coach():
    """
    A message classified as red_flag must route to red_flag handler,
    never to coach, even if it could be construed as a coaching question.
    """
    from entry.classifier import _INTENT_ROUTES
    assert _INTENT_ROUTES["red_flag"] == "red_flag"
    assert _INTENT_ROUTES["coaching"] == "coach"
    assert _INTENT_ROUTES.get("red_flag") != "coach"
