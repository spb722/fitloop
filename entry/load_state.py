from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from db.client import get_client
from schemas import State
from utils.logger import log_flow

logger = logging.getLogger(__name__)

_PARKED_STAGES = frozenset({
    "awaiting_meal_confirm",
    "awaiting_weight_confirm",
    "awaiting_workout_confirm",
})


def _parse_dt(s) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None


def load_state_node(state: State) -> dict:
    chat_id    = state["chat_id"]
    sb         = get_client()
    now        = datetime.now(timezone.utc)
    is_cron    = bool(state.get("cron_trigger"))

    res = (
        sb.table("clients")
        .select("*")
        .eq("chat_id", chat_id)
        .maybe_single()
        .execute()
    )

    row_data = res.data if res is not None else None
    if row_data is None:
        trial_ends = (now + timedelta(days=7)).isoformat()
        insert_data = {
            "chat_id": chat_id,
            "subscription_status": "trial",
            "trial_ends_at": trial_ends,
            "stage": "new",
        }
        if not is_cron:
            insert_data["last_user_message_at"] = now.isoformat()
        sb.table("clients").insert(insert_data).execute()
        current_stage = state.get("stage")
        effective_stage = current_stage if current_stage in _PARKED_STAGES else "new"
        log_flow(state.get("run_id", "??????"), "LOAD_STATE", f"stage={effective_stage}  sub=ok  (new user)")
        return {
            "stage": effective_stage,
            "subscription_ok": True,
            "profile": None,
            "onboarding_state": None,
        }

    row = row_data

    # Update last_user_message_at for real (non-cron) messages
    if not is_cron:
        sb.table("clients").update(
            {"last_user_message_at": now.isoformat()}
        ).eq("chat_id", chat_id).execute()

    trial_ends_at  = _parse_dt(row.get("trial_ends_at"))
    paid_until     = _parse_dt(row.get("paid_until"))
    subscription_ok = bool(
        (trial_ends_at is not None and now < trial_ends_at)
        or (paid_until is not None and now < paid_until)
    )

    db_stage      = row.get("stage") or "new"
    current_stage = state.get("stage")
    stage = current_stage if current_stage in _PARKED_STAGES else db_stage

    profile_part = ""
    p = row.get("profile") or {}
    if p.get("name"):
        profile_part = f"  profile={p['name']}/{p.get('goal', '?')}"
    sub_str = "ok" if subscription_ok else "EXPIRED"
    log_flow(state.get("run_id", "??????"), "LOAD_STATE", f"stage={stage}  sub={sub_str}{profile_part}")

    return {
        "stage": stage,
        "subscription_ok": subscription_ok,
        "profile": row.get("profile"),
        "onboarding_state": row.get("onboarding_state"),
    }
