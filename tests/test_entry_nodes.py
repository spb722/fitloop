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


def test_normalize_input_resets_stale_intent():
    """Intent is per-turn: a stale classifier intent from a prior turn (persisted
    by the checkpointer) must be cleared so a classifier-bypassing turn (e.g. a
    parked weight confirmation) does not spuriously route to memory_writer."""
    from entry.normalize_input import normalize_input_node

    result = normalize_input_node({"chat_id": "x", "text": "73 kg", "intent": "coaching"})
    assert result["intent"] is None


# ─── Voice transcription (Story 2.1) ──────────────────────────────────────────

def _make_groq_mock(text):
    """Patch target builder: groq.Groq() → client whose transcriptions.create returns .text."""
    from unittest.mock import MagicMock
    client = MagicMock()
    client.audio.transcriptions.create.return_value = MagicMock(text=text)
    groq_cls = MagicMock(return_value=client)
    return groq_cls, client


def test_normalize_input_transcribes_voice_when_text_empty():
    import base64
    from unittest.mock import patch
    import settings
    from entry.normalize_input import normalize_input_node

    groq_cls, client = _make_groq_mock("log my breakfast, two eggs and toast")
    audio_b64 = base64.b64encode(b"\x00\x01fake-ogg").decode()

    with patch("entry.normalize_input.Groq", groq_cls):
        result = normalize_input_node({"chat_id": "x", "audio_b64": audio_b64})

    assert result["text"] == "log my breakfast, two eggs and toast"
    assert result["audio_b64"] is None
    # transcription called with the configured Whisper model
    _, kwargs = client.audio.transcriptions.create.call_args
    assert kwargs["model"] == settings.WHISPER_MODEL
    # transcribed text recorded as the user turn (messages append)
    assert result["messages"] == [{"role": "user", "content": "log my breakfast, two eggs and toast"}]


def test_normalize_input_skips_transcription_when_text_present():
    from unittest.mock import patch
    from entry.normalize_input import normalize_input_node

    groq_cls, client = _make_groq_mock("should not be used")

    with patch("entry.normalize_input.Groq", groq_cls):
        result = normalize_input_node({"chat_id": "x", "text": "typed message"})

    client.audio.transcriptions.create.assert_not_called()
    assert result["text"] == "typed message"


def test_normalize_input_skips_transcription_when_text_and_audio_present():
    import base64
    from unittest.mock import patch
    from entry.normalize_input import normalize_input_node

    groq_cls, client = _make_groq_mock("should not be used")
    audio_b64 = base64.b64encode(b"audio").decode()

    with patch("entry.normalize_input.Groq", groq_cls):
        result = normalize_input_node({"chat_id": "x", "text": "typed", "audio_b64": audio_b64})

    client.audio.transcriptions.create.assert_not_called()
    assert result["text"] == "typed"
    assert result["audio_b64"] is None  # cleared even when transcription skipped


def test_normalize_input_handles_empty_audio_payload(caplog):
    """AC #4: an empty-string audio_b64 must be handled (not skipped): text="",
    audio_b64 cleared, WARNING logged, no Groq call, no raise."""
    import logging
    from unittest.mock import patch
    from entry.normalize_input import normalize_input_node

    groq_cls, client = _make_groq_mock("should not be used")

    with patch("entry.normalize_input.Groq", groq_cls), \
         caplog.at_level(logging.WARNING, logger="entry.normalize_input"):
        result = normalize_input_node({"chat_id": "x", "audio_b64": ""})

    assert result["text"] == ""
    assert result["audio_b64"] is None
    client.audio.transcriptions.create.assert_not_called()  # empty bytes short-circuit
    assert any("empty audio" in r.getMessage().lower() for r in caplog.records)


def test_normalize_input_swallows_transcription_error(caplog):
    import base64
    import logging
    from unittest.mock import MagicMock, patch
    from entry.normalize_input import normalize_input_node

    client = MagicMock()
    client.audio.transcriptions.create.side_effect = RuntimeError("bad audio")
    groq_cls = MagicMock(return_value=client)
    audio_b64 = base64.b64encode(b"corrupt").decode()

    with patch("entry.normalize_input.Groq", groq_cls), \
         caplog.at_level(logging.WARNING, logger="entry.normalize_input"):
        result = normalize_input_node({"chat_id": "x", "audio_b64": audio_b64})

    assert result["text"] == ""          # AC #4: falls back to empty, no raise
    assert result["audio_b64"] is None
    assert any("transcription" in r.getMessage().lower() for r in caplog.records)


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
