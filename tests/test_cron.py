"""
tests/test_cron.py — comprehensive tests for M4 cron / proactive messages.

Covers:
- triage routing for all three cron triggers
- cron bypasses M2/M3 gates
- checkin, weekly_summary, re_engagement worker nodes
- scheduler helper functions (get_active_users, run_checkins, etc.)
- Telegram outbound called for cron replies
- cooldown / duplicate-prevention logic
- chat_id isolation in all workers
"""
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch


# ─── Triage routing ──────────────────────────────────────────────────────────

def test_cron_checkin_routes_before_gates():
    from entry.triage import route_after_triage
    # cron_trigger fires even with no profile (would otherwise go to onboarding)
    assert route_after_triage({"chat_id": "u", "cron_trigger": "checkin"}) == "checkin"

def test_cron_weekly_summary_routes():
    from entry.triage import route_after_triage
    assert route_after_triage({"chat_id": "u", "cron_trigger": "weekly_summary"}) == "weekly_summary"

def test_cron_re_engagement_routes():
    from entry.triage import route_after_triage
    assert route_after_triage({"chat_id": "u", "cron_trigger": "re_engagement"}) == "re_engagement"

def test_cron_bypasses_subscription_gate():
    from entry.triage import route_after_triage
    state = {"chat_id": "u", "cron_trigger": "checkin", "subscription_ok": False}
    assert route_after_triage(state) == "checkin"

def test_cron_bypasses_onboarding_gate():
    from entry.triage import route_after_triage
    state = {"chat_id": "u", "cron_trigger": "checkin", "profile": None}
    assert route_after_triage(state) == "checkin"

def test_unknown_cron_trigger_falls_through():
    from entry.triage import route_after_triage
    # Unknown trigger is not in _CRON_ROUTES, falls through normal gates
    state = {"chat_id": "u", "cron_trigger": "unknown_trigger",
             "subscription_ok": True, "profile": {"name": "X"}, "stage": "active"}
    # No text/image → echo_stub
    assert route_after_triage(state) == "echo_stub"


# ─── checkin worker ───────────────────────────────────────────────────────────

def test_checkin_returns_reply(mock_cron_user):
    mock_response = MagicMock()
    mock_response.content = "Hey there! How did the week go?"
    mock_cron_user.table.return_value.select.return_value.eq.return_value.gte.return_value.lt.return_value.order.return_value.execute.return_value = MagicMock(data=[])

    with patch("workers.checkin._llm") as mock_llm:
        mock_llm.invoke.return_value = mock_response
        from workers.checkin import checkin_node
        result = checkin_node({"chat_id": "test", "profile": {"name": "Alice"}})

    assert result["reply"] == "Hey there! How did the week go?"
    assert result["cron_trigger"] is None


def test_checkin_clears_cron_trigger(mock_cron_user):
    mock_response = MagicMock()
    mock_response.content = "Check in!"
    mock_cron_user.table.return_value.select.return_value.eq.return_value.gte.return_value.lt.return_value.order.return_value.execute.return_value = MagicMock(data=[])

    with patch("workers.checkin._llm") as mock_llm:
        mock_llm.invoke.return_value = mock_response
        from workers.checkin import checkin_node
        result = checkin_node({"chat_id": "test", "cron_trigger": "checkin"})

    assert result["cron_trigger"] is None


def test_checkin_updates_last_sent(mock_cron_user):
    mock_response = MagicMock()
    mock_response.content = "Hi!"
    mock_cron_user.table.return_value.select.return_value.eq.return_value.gte.return_value.lt.return_value.order.return_value.execute.return_value = MagicMock(data=[])

    with patch("workers.checkin._llm") as mock_llm:
        mock_llm.invoke.return_value = mock_response
        from workers.checkin import checkin_node
        checkin_node({"chat_id": "test"})

    mock_cron_user.table.return_value.update.assert_called()


def test_checkin_reads_only_user_logs(mock_cron_user):
    mock_response = MagicMock()
    mock_response.content = "Good work!"
    select_chain = mock_cron_user.table.return_value.select.return_value.eq.return_value.gte.return_value.lt.return_value.order.return_value
    select_chain.execute.return_value = MagicMock(data=[])

    with patch("workers.checkin._llm") as mock_llm:
        mock_llm.invoke.return_value = mock_response
        from workers.checkin import checkin_node
        checkin_node({"chat_id": "user-xyz"})

    # Verify .eq("chat_id", "user-xyz") was called
    eq_call_args = [str(c) for c in mock_cron_user.table.return_value.select.return_value.eq.call_args_list]
    assert any("user-xyz" in s for s in eq_call_args)


# ─── weekly_summary worker ────────────────────────────────────────────────────

def test_weekly_summary_returns_reply(mock_cron_user):
    mock_response = MagicMock()
    mock_response.content = "Great week — logged 5 meals and 3 workouts."
    mock_cron_user.table.return_value.select.return_value.eq.return_value.gte.return_value.lt.return_value.order.return_value.execute.return_value = MagicMock(data=[])

    with patch("workers.weekly_summary._llm") as mock_llm:
        mock_llm.invoke.return_value = mock_response
        from workers.weekly_summary import weekly_summary_node
        result = weekly_summary_node({
            "chat_id": "test",
            "profile": {"name": "Bob", "goal": "maintain", "target_calories": 2400},
        })

    assert result["reply"] == "Great week — logged 5 meals and 3 workouts."
    assert result["cron_trigger"] is None


def test_weekly_summary_reads_7_days(mock_cron_user):
    mock_response = MagicMock()
    mock_response.content = "Summary."
    mock_cron_user.table.return_value.select.return_value.eq.return_value.gte.return_value.lt.return_value.order.return_value.execute.return_value = MagicMock(data=[])

    with patch("workers.weekly_summary._llm") as mock_llm, \
         patch("workers.weekly_summary._week_logs") as mock_logs:
        mock_llm.invoke.return_value = mock_response
        mock_logs.return_value = []
        from workers.weekly_summary import weekly_summary_node
        weekly_summary_node({"chat_id": "test-user"})

    mock_logs.assert_called_once_with("test-user")


# ─── re_engagement worker ─────────────────────────────────────────────────────

def test_re_engagement_returns_reply(mock_cron_user):
    from workers.re_engagement import re_engagement_node
    result = re_engagement_node({"chat_id": "test", "profile": {"name": "Carol"}})
    assert result["reply"] is not None
    assert "Carol" in result["reply"]
    assert result["cron_trigger"] is None


def test_re_engagement_updates_last_sent(mock_cron_user):
    from workers.re_engagement import re_engagement_node
    re_engagement_node({"chat_id": "test"})
    mock_cron_user.table.return_value.update.assert_called()


# ─── Scheduler: get_active_users ─────────────────────────────────────────────

def _make_active_users_mock(mock_sb, rows):
    """Wire mock_sb so table→select→or_→execute returns rows."""
    mock_sb.table.return_value.select.return_value.or_.return_value.execute.return_value = (
        MagicMock(data=rows)
    )


def test_get_active_users_returns_trial_users():
    future = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()
    rows = [
        {"chat_id": "active-1", "trial_ends_at": future, "paid_until": None, "stage": "active"},
    ]
    mock_sb = MagicMock()
    _make_active_users_mock(mock_sb, rows)

    with patch("cron.scheduler.get_client", return_value=mock_sb):
        from cron.scheduler import get_active_users
        users = get_active_users()

    chat_ids = [u["chat_id"] for u in users]
    assert "active-1" in chat_ids


def test_get_active_users_server_side_filter_called():
    """Verify .or_() is called (server-side filter, not Python-side)."""
    rows = [{"chat_id": "u1", "stage": "active"}]
    mock_sb = MagicMock()
    _make_active_users_mock(mock_sb, rows)

    with patch("cron.scheduler.get_client", return_value=mock_sb):
        from cron.scheduler import get_active_users
        get_active_users()

    mock_sb.table.return_value.select.return_value.or_.assert_called_once()
    or_arg = mock_sb.table.return_value.select.return_value.or_.call_args[0][0]
    assert "trial_ends_at.gte." in or_arg
    assert "paid_until.gte." in or_arg


def test_get_active_users_returns_paid_users():
    future = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
    rows = [{"chat_id": "paid-1", "trial_ends_at": None, "paid_until": future, "stage": "active"}]
    mock_sb = MagicMock()
    _make_active_users_mock(mock_sb, rows)

    with patch("cron.scheduler.get_client", return_value=mock_sb):
        from cron.scheduler import get_active_users
        users = get_active_users()

    assert len(users) == 1
    assert users[0]["chat_id"] == "paid-1"


def test_get_active_users_excludes_unonboarded_stages():
    """Users with stage new/onboarding/None are excluded even if subscription active."""
    future = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()
    rows = [
        {"chat_id": "new-u",        "stage": "new",        "trial_ends_at": future, "paid_until": None},
        {"chat_id": "onboarding-u", "stage": "onboarding", "trial_ends_at": future, "paid_until": None},
        {"chat_id": "null-stage-u", "stage": None,         "trial_ends_at": future, "paid_until": None},
        {"chat_id": "active-u",     "stage": "active",     "trial_ends_at": future, "paid_until": None},
    ]
    mock_sb = MagicMock()
    _make_active_users_mock(mock_sb, rows)

    with patch("cron.scheduler.get_client", return_value=mock_sb):
        from cron.scheduler import get_active_users
        users = get_active_users()

    chat_ids = [u["chat_id"] for u in users]
    assert "active-u" in chat_ids
    assert "new-u" not in chat_ids
    assert "onboarding-u" not in chat_ids
    assert "null-stage-u" not in chat_ids


# ─── Scheduler: invoke_cron_for_user ─────────────────────────────────────────

def test_invoke_cron_calls_graph_with_correct_state():
    # DATABASE_URL unset (conftest default) → dev branch uses the module graph,
    # invoked asynchronously via ainvoke (AD-5).
    mock_graph = MagicMock()
    mock_graph.ainvoke = AsyncMock(return_value={"reply": "Hello!", "cron_trigger": None})

    with patch("cron.scheduler.graph", mock_graph):
        from cron.scheduler import invoke_cron_for_user
        result = invoke_cron_for_user("chat-abc", "checkin")

    mock_graph.ainvoke.assert_awaited_once_with(
        {"chat_id": "chat-abc", "cron_trigger": "checkin"},
        config={"configurable": {"thread_id": "chat-abc"}, "recursion_limit": 25},
    )
    assert result["reply"] == "Hello!"


def test_invoke_cron_returns_none_on_error():
    mock_graph = MagicMock()
    mock_graph.ainvoke = AsyncMock(side_effect=RuntimeError("DB down"))

    with patch("cron.scheduler.graph", mock_graph):
        from cron.scheduler import invoke_cron_for_user
        result = invoke_cron_for_user("chat-err", "checkin")

    assert result is None


def test_invoke_cron_casts_int_chat_id_to_str():
    """AD-4: an int chat_id from Supabase becomes the same str thread_id the bot uses."""
    mock_graph = MagicMock()
    mock_graph.ainvoke = AsyncMock(return_value={"reply": "hi", "cron_trigger": None})

    with patch("cron.scheduler.graph", mock_graph):
        from cron.scheduler import invoke_cron_for_user
        invoke_cron_for_user(12345, "checkin")

    args, kwargs = mock_graph.ainvoke.await_args
    assert args[0]["chat_id"] == "12345"
    thread_id = kwargs["config"]["configurable"]["thread_id"]
    assert thread_id == "12345" and isinstance(thread_id, str)


class _AsyncCM:
    """Minimal async context manager standing in for from_conn_string(...)."""

    def __init__(self, value):
        self.value = value
        self.entered = False
        self.exited = False

    async def __aenter__(self):
        self.entered = True
        return self.value

    async def __aexit__(self, *exc):
        self.exited = True
        return False


def test_invoke_cron_attaches_tracing_when_enabled():
    """AC #2: cron merges langfuse_config(chat_id, trigger) into the invoke config."""
    mock_graph = MagicMock()
    mock_graph.ainvoke = AsyncMock(return_value={"reply": "yo", "cron_trigger": None})
    trace_frag = {"callbacks": ["H"], "metadata": {"langfuse_session_id": "chat-t"}}
    lf = MagicMock(return_value=trace_frag)

    with patch("cron.scheduler.graph", mock_graph), \
         patch("cron.scheduler.langfuse_config", lf):
        from cron.scheduler import invoke_cron_for_user
        invoke_cron_for_user("chat-t", "checkin")

    lf.assert_called_once_with("chat-t", "checkin")  # tagged with the trigger
    _args, kwargs = mock_graph.ainvoke.await_args
    config = kwargs["config"]
    assert config["configurable"]["thread_id"] == "chat-t"
    assert config["callbacks"] == ["H"]
    assert config["metadata"] == {"langfuse_session_id": "chat-t"}


def test_invoke_cron_opens_per_run_postgres_context_when_db_set():
    """AC #1/#4/#5: DB set → per-run from_conn_string context, async ainvoke, clean close."""
    saver = object()
    cm = _AsyncCM(saver)
    from_conn_string = MagicMock(return_value=cm)
    persistent_graph = MagicMock()
    persistent_graph.ainvoke = AsyncMock(return_value={"reply": "yo", "cron_trigger": None})

    with patch("cron.scheduler.settings.DATABASE_URL", "postgresql://localhost/db"), \
         patch("cron.scheduler.AsyncPostgresSaver") as saver_cls, \
         patch("cron.scheduler.build_graph_async", AsyncMock(return_value=persistent_graph)) as bga:
        saver_cls.from_conn_string = from_conn_string
        from cron.scheduler import invoke_cron_for_user
        result = invoke_cron_for_user("chat-db", "checkin")

    from_conn_string.assert_called_once_with("postgresql://localhost/db")
    assert cm.entered and cm.exited            # connection opened and closed (AC #5)
    bga.assert_awaited_once_with(saver)         # compiled with the per-run saver
    persistent_graph.ainvoke.assert_awaited_once()
    assert result["reply"] == "yo"


# ─── Scheduler: run_checkins ─────────────────────────────────────────────────

def test_run_checkins_sends_telegram(mock_cron_user):
    future = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()
    users = [{"chat_id": "u1", "trial_ends_at": future, "paid_until": None,
              "last_checkin_sent_at": None, "last_user_message_at": None,
              "last_reengagement_sent_at": None, "last_weekly_summary_sent_at": None}]

    mock_graph = MagicMock()
    mock_graph.ainvoke = AsyncMock(return_value={"reply": "Check in!", "cron_trigger": None})

    with patch("cron.scheduler.get_active_users", return_value=users), \
         patch("cron.scheduler.graph", mock_graph), \
         patch("cron.scheduler.send_reply") as mock_send:
        from cron.scheduler import run_checkins
        results = run_checkins()

    mock_send.assert_called_once_with("u1", "Check in!")
    assert results[0]["status"] == "sent"


def test_run_checkins_skips_recent_cooldown():
    recent = (datetime.now(timezone.utc) - timedelta(hours=5)).isoformat()
    future = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()
    users = [{"chat_id": "u2", "trial_ends_at": future, "paid_until": None,
              "last_checkin_sent_at": recent, "last_user_message_at": None,
              "last_reengagement_sent_at": None, "last_weekly_summary_sent_at": None}]

    with patch("cron.scheduler.get_active_users", return_value=users), \
         patch("cron.scheduler.send_reply") as mock_send:
        from cron.scheduler import run_checkins
        results = run_checkins()

    mock_send.assert_not_called()
    assert results[0]["status"] == "skipped_cooldown"


# ─── Scheduler: run_reengagements ────────────────────────────────────────────

def test_run_reengagements_skips_active_user():
    recent = (datetime.now(timezone.utc) - timedelta(hours=12)).isoformat()
    future = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()
    users = [{"chat_id": "active-u", "trial_ends_at": future, "paid_until": None,
              "last_user_message_at": recent,
              "last_checkin_sent_at": None, "last_reengagement_sent_at": None,
              "last_weekly_summary_sent_at": None}]

    with patch("cron.scheduler.get_active_users", return_value=users), \
         patch("cron.scheduler.send_reply") as mock_send:
        from cron.scheduler import run_reengagements
        results = run_reengagements(silent_days=3)

    mock_send.assert_not_called()
    assert results[0]["status"] == "skipped_active"


def test_run_reengagements_skips_user_with_no_last_message():
    """Users that have never messaged should be skipped for re-engagement."""
    future = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()
    users = [{"chat_id": "never-messaged", "trial_ends_at": future, "paid_until": None,
              "last_user_message_at": None, "last_reengagement_sent_at": None,
              "last_checkin_sent_at": None, "last_weekly_summary_sent_at": None}]

    with patch("cron.scheduler.get_active_users", return_value=users), \
         patch("cron.scheduler.send_reply") as mock_send:
        from cron.scheduler import run_reengagements
        results = run_reengagements(silent_days=3)

    mock_send.assert_not_called()
    assert len(results) == 0


def test_run_reengagements_sends_to_silent_user():
    old = (datetime.now(timezone.utc) - timedelta(days=5)).isoformat()
    future = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()
    users = [{"chat_id": "silent-u", "trial_ends_at": future, "paid_until": None,
              "last_user_message_at": old, "last_reengagement_sent_at": None,
              "last_checkin_sent_at": None, "last_weekly_summary_sent_at": None}]

    mock_graph = MagicMock()
    mock_graph.ainvoke = AsyncMock(return_value={"reply": "Miss you!", "cron_trigger": None})

    with patch("cron.scheduler.get_active_users", return_value=users), \
         patch("cron.scheduler.graph", mock_graph), \
         patch("cron.scheduler.send_reply") as mock_send:
        from cron.scheduler import run_reengagements
        results = run_reengagements(silent_days=3)

    mock_send.assert_called_once_with("silent-u", "Miss you!")
    assert results[0]["status"] == "sent"
