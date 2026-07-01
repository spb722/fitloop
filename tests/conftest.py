import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("SUPABASE_URL",           "https://test.supabase.co")
os.environ.setdefault("SUPABASE_KEY",           "test-key")
os.environ.setdefault("GROQ_API_KEY",           "test-groq-key")
os.environ.setdefault("GROQ_BASE_URL",          "https://api.groq.com/openai/v1")
os.environ.setdefault("DATABASE_URL",           "")
os.environ.setdefault("TELEGRAM_BOT_TOKEN",     "123:test-token")

from unittest.mock import MagicMock, patch  # noqa: E402

import pytest  # noqa: E402

from graph import build_graph  # noqa: E402


# ── Hermetic default: stub the tool-calling agents ────────────────────────────
# The Nutrition and Training agents wrap a live LLM. Without this, any test that
# routes a meal/workout/plan message through the full graph would make a real
# network call (and pass only because create_agent swallows auth errors). This
# autouse fixture replaces both agent objects with stubs returning a canned
# reply. Tests that need specific agent behaviour patch these explicitly inside
# their own `with patch(...)` block, which overrides this default.
@pytest.fixture(autouse=True)
def _stub_agents():
    from langchain_core.messages import AIMessage

    na = MagicMock()
    na.invoke.return_value = {"messages": [AIMessage(content="(stubbed nutrition agent reply)")]}
    ta = MagicMock()
    ta.invoke.return_value = {"messages": [AIMessage(content="(stubbed training agent reply)")]}
    with patch("agents.nutrition_agent.nutrition_agent", na), \
         patch("agents.training_agent.training_agent", ta):
        yield


# ── Hermetic default: safe pgvector client for coach/memory_writer ────────────
# coach_node/memory_writer_node hold a module-level `_sb = get_client()`. Any
# graph-level test that reaches those nodes would otherwise hit a real client.
# Patch both with a mock whose select/rpc/upsert/delete chains return empty data,
# so retrieve/list return [] unless a test overrides these functions explicitly.
@pytest.fixture(autouse=True)
def _stub_memory_sb():
    m = MagicMock()
    m.table.return_value.select.return_value.eq.return_value.execute.return_value = MagicMock(data=[])
    m.table.return_value.delete.return_value.eq.return_value.execute.return_value = MagicMock(data=[])
    m.table.return_value.upsert.return_value.execute.return_value = MagicMock(data=[])
    m.rpc.return_value.execute.return_value = MagicMock(data=[])
    # Default-stub episode retrieval so coach/graph tests don't call the real
    # (embedding) function; tests that assert on episodes override this.
    with patch("workers.coach._sb", m), patch("workers.memory_writer._sb", m), \
         patch("workers.coach.retrieve_relevant_episodes", return_value=[]):
        yield


# ── Time helpers ──────────────────────────────────────────────────────────────

def _future_ts(days: int = 7) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()

def _past_ts(days: int = 7) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


# ── Supabase mock helpers ─────────────────────────────────────────────────────

def _make_sb_mock(clients_data):
    """clients_data: None → new user (empty), dict → existing row."""
    mock = MagicMock()
    (
        mock.table.return_value
        .select.return_value
        .eq.return_value
        .maybe_single.return_value
        .execute.return_value
    ) = MagicMock(data=clients_data)
    mock.table.return_value.insert.return_value.execute.return_value = MagicMock(data=[])
    mock.table.return_value.update.return_value.eq.return_value.execute.return_value = MagicMock(data=[])
    return mock


def _active_user_row(chat_id: str = "test") -> dict:
    return {
        "chat_id": chat_id,
        "subscription_status": "trial",
        "trial_ends_at": _future_ts(7),
        "paid_until": None,
        "stage": "active",
        "profile": {
            "name": "Test User", "age": 30, "sex": "male",
            "weight_kg": 70.0, "height_cm": 170.0,
            "goal": "maintain", "training_level": "intermediate",
            "training_days": 3, "equipment": "full_gym",
            "dietary_pref": "no_restriction",
            "allergies": "none", "medical_conditions": "none",
            "target_calories": 2389, "target_protein_g": 140,
            "target_fat_g": 66, "target_carbs_g": 263,
        },
        "onboarding_state": None,
    }


def _active_user_row_with_cron(chat_id: str = "test", silent_days: int = 5) -> dict:
    """Active user who has been silent for silent_days days — eligible for re-engagement."""
    last_msg = (datetime.now(timezone.utc) - timedelta(days=silent_days)).isoformat()
    row = _active_user_row(chat_id)
    row["last_user_message_at"] = last_msg
    row["last_checkin_sent_at"] = None
    row["last_weekly_summary_sent_at"] = None
    row["last_reengagement_sent_at"] = None
    return row


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture
def mock_supabase_empty():
    """New user (no existing row) — used for load_state insert tests."""
    mock = _make_sb_mock(None)
    with patch("db.client._client", mock), \
         patch("workers.meal_logger._sb", mock), \
         patch("workers.weight_logger._sb", mock), \
         patch("workers.workout_logger._sb", mock), \
         patch("workers.checkin._sb", mock), \
         patch("workers.weekly_summary._sb", mock), \
         patch("workers.re_engagement._sb", mock):
        yield mock


@pytest.fixture
def mock_supabase_existing():
    """Existing active user with profile — used for load_state existing-user tests."""
    row = {
        "chat_id": "old-42",
        "subscription_status": "trial",
        "trial_ends_at": _future_ts(7),
        "paid_until": None,
        "stage": "active",
        "profile": {"name": "Old User"},
        "onboarding_state": None,
    }
    mock = _make_sb_mock(row)
    with patch("db.client._client", mock), \
         patch("workers.meal_logger._sb", mock), \
         patch("workers.weight_logger._sb", mock), \
         patch("workers.workout_logger._sb", mock), \
         patch("workers.checkin._sb", mock), \
         patch("workers.weekly_summary._sb", mock), \
         patch("workers.re_engagement._sb", mock):
        yield mock


@pytest.fixture
def mock_active_user():
    """Active onboarded user — used by the test_graph fixture and graph-level tests."""
    mock = _make_sb_mock(_active_user_row())
    with patch("db.client._client", mock), \
         patch("workers.meal_logger._sb", mock), \
         patch("workers.weight_logger._sb", mock), \
         patch("workers.workout_logger._sb", mock), \
         patch("workers.checkin._sb", mock), \
         patch("workers.weekly_summary._sb", mock), \
         patch("workers.re_engagement._sb", mock):
        yield mock


@pytest.fixture
def mock_new_user():
    """New user (no row) — for onboarding gate tests."""
    mock = _make_sb_mock(None)
    with patch("db.client._client", mock), \
         patch("workers.meal_logger._sb", mock), \
         patch("workers.weight_logger._sb", mock), \
         patch("workers.workout_logger._sb", mock), \
         patch("workers.onboarding._sb", mock), \
         patch("workers.checkin._sb", mock), \
         patch("workers.weekly_summary._sb", mock), \
         patch("workers.re_engagement._sb", mock):
        yield mock


@pytest.fixture
def mock_expired_user():
    """User whose trial has ended and has no paid_until — subscription gate test."""
    row = {
        "chat_id": "expired-1",
        "subscription_status": "trial",
        "trial_ends_at": _past_ts(3),
        "paid_until": None,
        "stage": "active",
        "profile": {"name": "Expired User"},
        "onboarding_state": None,
    }
    mock = _make_sb_mock(row)
    with patch("db.client._client", mock), \
         patch("workers.meal_logger._sb", mock), \
         patch("workers.weight_logger._sb", mock), \
         patch("workers.workout_logger._sb", mock), \
         patch("workers.checkin._sb", mock), \
         patch("workers.weekly_summary._sb", mock), \
         patch("workers.re_engagement._sb", mock):
        yield mock


@pytest.fixture
def mock_onboarding_user(request):
    """User mid-onboarding. Pass step and answers via indirect or use defaults."""
    step    = getattr(request, "param", {}).get("step", 1)
    answers = getattr(request, "param", {}).get("answers", {})
    row = {
        "chat_id": "onboarding-1",
        "subscription_status": "trial",
        "trial_ends_at": _future_ts(7),
        "paid_until": None,
        "stage": "onboarding",
        "profile": None,
        "onboarding_state": {"step": step, "answers": answers},
    }
    mock = _make_sb_mock(row)
    with patch("db.client._client", mock), \
         patch("workers.meal_logger._sb", mock), \
         patch("workers.weight_logger._sb", mock), \
         patch("workers.workout_logger._sb", mock), \
         patch("workers.onboarding._sb", mock), \
         patch("workers.checkin._sb", mock), \
         patch("workers.weekly_summary._sb", mock), \
         patch("workers.re_engagement._sb", mock):
        yield mock


@pytest.fixture
def mock_cron_user():
    """Active user with scheduling metadata — for cron worker tests."""
    mock = _make_sb_mock(_active_user_row_with_cron())
    with patch("db.client._client", mock), \
         patch("workers.meal_logger._sb", mock), \
         patch("workers.weight_logger._sb", mock), \
         patch("workers.workout_logger._sb", mock), \
         patch("workers.checkin._sb", mock), \
         patch("workers.weekly_summary._sb", mock), \
         patch("workers.re_engagement._sb", mock):
        yield mock


@pytest.fixture
def test_graph(mock_active_user):
    """
    Graph fixture. Uses mock_active_user so integration tests bypass the M2
    onboarding/subscription gates and reach meal_logger directly (same as M0/M1).
    """
    return build_graph()
