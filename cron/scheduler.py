"""
cron/scheduler.py — FitAgent proactive cron scheduler.

Run by an external scheduler (crontab, Railway cron, GitHub Actions):
    python -m cron.scheduler checkin
    python -m cron.scheduler weekly_summary
    python -m cron.scheduler re_engagement [silent_days]

Stateless — LangGraph checkpointer manages per-user state.
"""
from __future__ import annotations
import logging
import sys
from datetime import datetime, timedelta, timezone

from channel.telegram_out import send_reply
from db.client import get_client
from graph import graph

logger = logging.getLogger(__name__)


def _parse_dt(s) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None


_EXCLUDED_STAGES = {"new", "onboarding"}


def get_active_users() -> list[dict]:
    """Return onboarded clients with an active trial or paid subscription.

    The subscription filter is applied server-side via Supabase .or_() to avoid
    fetching the full table.  Stage filtering is done in Python because combining
    OR with NOT-IN in a single Supabase query is cumbersome.
    """
    sb      = get_client()
    now_iso = datetime.now(timezone.utc).isoformat()
    logger.debug("Cron get_active_users: server-side filter active_since=%s", now_iso)

    res = (
        sb.table("clients")
        .select(
            "chat_id, stage, profile, last_user_message_at, "
            "last_checkin_sent_at, last_weekly_summary_sent_at, "
            "last_reengagement_sent_at"
        )
        .or_(f"trial_ends_at.gte.{now_iso},paid_until.gte.{now_iso}")
        .execute()
    )

    users = [
        u for u in (res.data or [])
        if u.get("stage") not in _EXCLUDED_STAGES and u.get("stage") is not None
    ]
    logger.info("Cron get_active_users: %d eligible users found", len(users))
    return users


def invoke_cron_for_user(chat_id: str, trigger: str) -> dict | None:
    """Invoke the graph for a single user with a cron trigger."""
    try:
        return graph.invoke(
            {"chat_id": chat_id, "cron_trigger": trigger},
            config={"configurable": {"thread_id": chat_id}},
        )
    except Exception as exc:
        logger.error("cron %s failed for %s: %s", trigger, chat_id, exc)
        return None


def _send(chat_id: str, result: dict | None) -> str:
    reply = result.get("reply") if result else None
    if not reply:
        return "no_reply"
    try:
        send_reply(chat_id, reply)
        return "sent"
    except Exception as exc:
        logger.error("send_reply failed for %s: %s", chat_id, exc)
        return "send_error"


def run_checkins(force: bool = False) -> list[dict]:
    """Daily check-ins. Skipped if sent < 20 hours ago."""
    now, results = datetime.now(timezone.utc), []
    for user in get_active_users():
        chat_id = user["chat_id"]
        if not force:
            last = _parse_dt(user.get("last_checkin_sent_at"))
            if last and (now - last).total_seconds() < 20 * 3600:
                results.append({"chat_id": chat_id, "status": "skipped_cooldown"})
                continue
        results.append({"chat_id": chat_id, "status": _send(chat_id, invoke_cron_for_user(chat_id, "checkin"))})
    return results


def run_weekly_summaries(force: bool = False) -> list[dict]:
    """Weekly summaries. Skipped if sent < 6 days ago."""
    now, results = datetime.now(timezone.utc), []
    for user in get_active_users():
        chat_id = user["chat_id"]
        if not force:
            last = _parse_dt(user.get("last_weekly_summary_sent_at"))
            if last and (now - last).total_seconds() < 6 * 24 * 3600:
                results.append({"chat_id": chat_id, "status": "skipped_cooldown"})
                continue
        results.append({"chat_id": chat_id, "status": _send(chat_id, invoke_cron_for_user(chat_id, "weekly_summary"))})
    return results


def run_reengagements(silent_days: int = 3, force: bool = False) -> list[dict]:
    """Re-engagement nudges for users silent for silent_days days."""
    now     = datetime.now(timezone.utc)
    cutoff  = now - timedelta(days=silent_days)
    results = []
    for user in get_active_users():
        chat_id = user["chat_id"]
        if not force:
            if not user.get("last_user_message_at"):
                continue  # never messaged, skip re-engagement
            last_msg = _parse_dt(user.get("last_user_message_at"))
            if last_msg and last_msg >= cutoff:
                results.append({"chat_id": chat_id, "status": "skipped_active"})
                continue
            last_re = _parse_dt(user.get("last_reengagement_sent_at"))
            if last_re and (now - last_re).total_seconds() < silent_days * 24 * 3600:
                results.append({"chat_id": chat_id, "status": "skipped_cooldown"})
                continue
        results.append({"chat_id": chat_id, "status": _send(chat_id, invoke_cron_for_user(chat_id, "re_engagement"))})
    return results


if __name__ == "__main__":
    trigger     = sys.argv[1] if len(sys.argv) > 1 else "checkin"
    silent_days = int(sys.argv[2]) if len(sys.argv) > 2 else 3
    logging.basicConfig(level=logging.INFO)
    if trigger == "checkin":
        for r in run_checkins(): print(r)
    elif trigger == "weekly_summary":
        for r in run_weekly_summaries(): print(r)
    elif trigger == "re_engagement":
        for r in run_reengagements(silent_days=silent_days): print(r)
    else:
        print(f"Unknown trigger: {trigger}")
        sys.exit(1)
