from datetime import datetime, timedelta, timezone


def test_load_state_new_user_inserts_row(mock_supabase_empty):
    from entry.load_state import load_state_node

    result = load_state_node({"chat_id": "new-user"})

    assert result["stage"] == "new"
    assert result["subscription_ok"] is True
    assert result["profile"] is None
    mock_supabase_empty.table.return_value.insert.assert_called_once()


def test_load_state_existing_user_skips_insert(mock_supabase_existing):
    from entry.load_state import load_state_node

    result = load_state_node({"chat_id": "old-42"})

    assert result["profile"]["name"] == "Old User"
    assert result["subscription_ok"] is True
    assert result["stage"] == "active"
    mock_supabase_existing.table.return_value.insert.assert_not_called()


def test_load_state_preserves_awaiting_meal_confirm(mock_supabase_empty):
    from entry.load_state import load_state_node

    # Checkpoint has parked stage — load_state must not overwrite it
    result = load_state_node({"chat_id": "user-x", "stage": "awaiting_meal_confirm"})
    assert result["stage"] == "awaiting_meal_confirm"


def test_normalize_input_passes_text_unchanged():
    from entry.normalize_input import normalize_input_node

    result = normalize_input_node({"chat_id": "x", "text": "hello world"})
    assert result["text"] == "hello world"


def test_triage_parked_flow_gate():
    from entry.triage import route_after_triage

    # Parked clarify flow always wins regardless of subscription/profile
    assert route_after_triage({"chat_id": "x", "stage": "awaiting_meal_confirm"}) == "nutrition_agent"
    assert route_after_triage({"chat_id": "x", "stage": "awaiting_weight_confirm"}) == "weight_logger"
    assert route_after_triage({"chat_id": "x", "stage": "awaiting_workout_confirm"}) == "workout_logger"
    # pending dict must carry a 'worker' key; malformed pending falls back to out_of_scope
    assert route_after_triage({"chat_id": "x", "pending": {"worker": "weight_logger"}}) == "weight_logger"
    assert route_after_triage({"chat_id": "x", "pending": {"foo": "bar"}}) == "out_of_scope"


def test_triage_active_user_routing():
    from entry.triage import route_after_triage

    active = {"chat_id": "x", "subscription_ok": True, "profile": {"name": "X"}, "stage": "active"}
    assert route_after_triage({**active, "text": "hi"}) == "classifier"  # text → classifier in M3
    assert route_after_triage({**active, "image_b64": "abc"}) == "nutrition_agent"  # image-only → direct
    assert route_after_triage({**active, "text": "hi", "image_b64": "abc"}) == "classifier"  # both → classifier
    assert route_after_triage(active) == "echo_stub"  # nothing to process


def test_triage_subscription_gate():
    from entry.triage import route_after_triage

    assert route_after_triage({"chat_id": "x", "subscription_ok": False, "text": "hi"}) == "payment_required"


def test_triage_profile_gate():
    from entry.triage import route_after_triage

    # No profile → onboarding
    assert route_after_triage({"chat_id": "x", "subscription_ok": True, "profile": None, "text": "hi"}) == "onboarding"
    # stage=new → onboarding
    assert route_after_triage({"chat_id": "x", "subscription_ok": True, "profile": {"name": "X"}, "stage": "new"}) == "onboarding"
    # stage=onboarding → onboarding
    assert route_after_triage({"chat_id": "x", "subscription_ok": True, "profile": {"name": "X"}, "stage": "onboarding"}) == "onboarding"
    # Active user with profile + text → classifier (M3)
    assert route_after_triage({"chat_id": "x", "subscription_ok": True, "profile": {"name": "X"}, "stage": "active", "text": "hi"}) == "classifier"
