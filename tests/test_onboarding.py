"""tests/test_onboarding.py — unit tests for the onboarding state machine."""
from unittest.mock import MagicMock, patch

import pytest

from schemas import OnboardingParseDecision
from workers.onboarding import QUESTIONS, _parse, compute_targets


def _decision(value):
    return OnboardingParseDecision(value=value)


# ── Parser tests ──────────────────────────────────────────────────────────────

def test_parse_age():
    assert _parse("age", "25 years old") == 25
    assert _parse("age", "30") == 30

def test_parse_age_returns_none_on_no_digit():
    assert _parse("age", "not sure") is None

def test_parse_weight():
    assert _parse("weight_kg", "72.5 kg") == 72.5
    assert _parse("weight_kg", "68") == 68.0

def test_parse_weight_returns_none_on_no_digit():
    assert _parse("weight_kg", "not sure") is None

def test_parse_sex_maps_male():
    with patch("workers.onboarding._parse_llm") as mock_llm:
        mock_llm.invoke.return_value = _decision("male")
        assert _parse("sex", "male") == "male"

def test_parse_sex_maps_female():
    with patch("workers.onboarding._parse_llm") as mock_llm:
        mock_llm.invoke.return_value = _decision("female")
        assert _parse("sex", "F") == "female"

def test_parse_sex_returns_none_on_unclear():
    with patch("workers.onboarding._parse_llm") as mock_llm:
        mock_llm.invoke.return_value = _decision(None)
        assert _parse("sex", "sorry i didn't understand") is None

def test_parse_goal_lose_weight():
    with patch("workers.onboarding._parse_llm") as mock_llm:
        mock_llm.invoke.return_value = _decision("lose_weight")
        assert _parse("goal", "I want to lose weight") == "lose_weight"

def test_parse_goal_returns_none_on_unclear():
    with patch("workers.onboarding._parse_llm") as mock_llm:
        mock_llm.invoke.return_value = _decision(None)
        assert _parse("goal", "hmm not sure") is None

def test_parse_training_level_intermediate():
    with patch("workers.onboarding._parse_llm") as mock_llm:
        mock_llm.invoke.return_value = _decision("intermediate")
        assert _parse("training_level", "intermediate") == "intermediate"

def test_parse_training_level_returns_none_on_confusion():
    with patch("workers.onboarding._parse_llm") as mock_llm:
        mock_llm.invoke.return_value = _decision(None)
        assert _parse("training_level", "sorry i didn't understand") is None

def test_parse_llm_hallucination_guard():
    with patch("workers.onboarding._parse_llm") as mock_llm:
        mock_llm.invoke.return_value = _decision("expert")  # not in allowed list
        assert _parse("training_level", "very advanced") is None

def test_parse_name_raw():
    assert _parse("name", "  Alice ") == "Alice"

def test_parse_allergies_raw():
    assert _parse("allergies", "nuts, dairy") == "nuts, dairy"
    assert _parse("allergies", "none")        == "none"


# ── Calorie target tests ──────────────────────────────────────────────────────

def test_compute_targets_male_maintain():
    answers = {
        "weight_kg": 70, "height_cm": 175, "age": 30,
        "sex": "male", "goal": "maintain", "training_days": 3,
    }
    t = compute_targets(answers)
    # BMR = 10*70 + 6.25*175 - 5*30 + 5 = 700 + 1093.75 - 150 + 5 = 1648.75
    # TDEE = 1648.75 * 1.375 = 2267.03 → rounded
    assert t["target_calories"] == round(1648.75 * 1.375)
    assert t["target_protein_g"] == 140  # 70 * 2
    assert t["target_fat_g"] > 0
    assert t["target_carbs_g"] > 0

def test_compute_targets_female_lose():
    answers = {
        "weight_kg": 60, "height_cm": 165, "age": 28,
        "sex": "female", "goal": "lose_weight", "training_days": 4,
    }
    t = compute_targets(answers)
    # BMR = 10*60 + 6.25*165 - 5*28 - 161 = 600 + 1031.25 - 140 - 161 = 1330.25
    # TDEE = 1330.25 * 1.55 = 2061.89; deficit = 2061.89 - 500 = 1561.89 → 1562
    assert t["target_calories"] == round(max(1200, 1330.25 * 1.55 - 500))
    assert t["target_protein_g"] == 120  # 60 * 2

def test_compute_targets_minimum_floor():
    answers = {
        "weight_kg": 40, "height_cm": 150, "age": 70,
        "sex": "female", "goal": "lose_weight", "training_days": 1,
    }
    t = compute_targets(answers)
    assert t["target_calories"] >= 1200


# ── Onboarding node tests ─────────────────────────────────────────────────────

def test_onboarding_asks_first_question():
    """First call (no prior state) should ask the first question."""
    mock_sb = MagicMock()
    mock_sb.table.return_value.update.return_value.eq.return_value.execute.return_value = MagicMock()

    with patch("workers.onboarding._sb", mock_sb):
        from workers.onboarding import onboarding_node
        result = onboarding_node({"chat_id": "u1", "text": ""})

    assert result["stage"] == "onboarding"
    assert result["reply"] is not None
    assert "name" in result["reply"].lower() or "set" in result["reply"].lower()
    assert result["onboarding_state"]["step"] == 1
    assert result["onboarding_state"]["answers"] == {}


def test_onboarding_advances_step():
    """Answering a question advances step and stores the answer."""
    mock_sb = MagicMock()
    mock_sb.table.return_value.update.return_value.eq.return_value.execute.return_value = MagicMock()

    state = {
        "chat_id": "u1",
        "text": "Alice",
        "onboarding_state": {"step": 1, "answers": {}},
    }
    with patch("workers.onboarding._sb", mock_sb):
        from workers.onboarding import onboarding_node
        result = onboarding_node(state)

    assert result["stage"] == "onboarding"
    assert result["onboarding_state"]["answers"]["name"] == "Alice"
    assert result["onboarding_state"]["step"] == 2


def test_onboarding_reasks_on_unparseable_constrained_field():
    """When LLM returns None for a constrained field, step does not advance."""
    mock_sb = MagicMock()
    mock_sb.table.return_value.update.return_value.eq.return_value.execute.return_value = MagicMock()

    # step=3 means question[2] = ("sex", "Are you male or female?") was just asked
    state = {
        "chat_id": "u1",
        "text": "sorry i didn't understand",
        "onboarding_state": {"step": 3, "answers": {"name": "Alice", "age": 25}},
    }
    with patch("workers.onboarding._sb", mock_sb), \
         patch("workers.onboarding._parse_llm") as mock_llm:
        mock_llm.invoke.return_value = _decision(None)
        from workers.onboarding import onboarding_node
        result = onboarding_node(state)

    assert result["onboarding_state"]["step"] == 3
    assert "sex" not in result["onboarding_state"]["answers"]
    assert result["stage"] == "onboarding"
    assert "sorry" in result["reply"].lower()


def test_onboarding_reasks_on_unparseable_numeric_field():
    """When a numeric field has no digit, step does not advance."""
    mock_sb = MagicMock()
    mock_sb.table.return_value.update.return_value.eq.return_value.execute.return_value = MagicMock()

    # step=2 means question[1] = ("age", "How old are you?") was just asked
    state = {
        "chat_id": "u1",
        "text": "no idea",
        "onboarding_state": {"step": 2, "answers": {"name": "Alice"}},
    }
    with patch("workers.onboarding._sb", mock_sb):
        from workers.onboarding import onboarding_node
        result = onboarding_node(state)

    assert result["onboarding_state"]["step"] == 2
    assert "age" not in result["onboarding_state"]["answers"]
    assert result["stage"] == "onboarding"
    assert "sorry" in result["reply"].lower()


def test_onboarding_completes_and_writes_profile():
    """After all 12 answers, profile is written and stage becomes active."""
    mock_sb = MagicMock()
    mock_sb.table.return_value.update.return_value.eq.return_value.execute.return_value = MagicMock()

    all_answers = {
        "name": "Bob", "age": 25, "sex": "male",
        "weight_kg": 75.0, "height_cm": 180.0,
        "goal": "maintain", "training_level": "intermediate",
        "training_days": 4, "equipment": "full_gym",
        "dietary_pref": "no_restriction",
        "allergies": "none",
    }
    # step=12 means all 12 questions have been asked; user is answering question 11
    state = {
        "chat_id": "u1",
        "text": "none",  # answer to medical_conditions (question 11)
        "onboarding_state": {"step": 12, "answers": all_answers},
    }
    with patch("workers.onboarding._sb", mock_sb):
        from workers.onboarding import onboarding_node
        result = onboarding_node(state)

    assert result["stage"] == "active"
    assert result["profile"] is not None
    assert "target_calories" in result["profile"]
    assert result["profile"]["target_protein_g"] == 150  # 75 * 2
    assert result["onboarding_state"] is None
    # DB update should have been called with stage=active
    mock_sb.table.return_value.update.assert_called()
