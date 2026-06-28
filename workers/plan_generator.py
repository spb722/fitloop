"""
workers/plan_generator.py — assigns a workout plan template to a user.

Design principle (same as every worker):
  LLM SELECTS a template from a server-filtered shortlist.
  Code EXECUTES: DB reads, equipment/contraindication filtering,
  plan_json assembly, DB writes, and reply formatting.
  LLM never writes to the database and never invents template IDs.
"""
from __future__ import annotations

import logging
from pathlib import Path

from langchain_core.prompts import ChatPromptTemplate
from langchain_openai import ChatOpenAI

import settings
from db.client import get_client
from schemas import State, WorkoutTemplateSelection
from utils.logger import log_flow

logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------
# Module-level singletons — created once, reused across invocations.
# --------------------------------------------------------------------------
_sb = get_client()

_PROMPT_TEXT = (Path(__file__).parent.parent / "prompts" / "plan_generator.md").read_text()
_prompt = ChatPromptTemplate.from_template(_PROMPT_TEXT)

_llm = ChatOpenAI(
    model=settings.MODEL_STRONG,
    base_url=settings.GROQ_BASE_URL,
    api_key=settings.GROQ_API_KEY,
)


# --------------------------------------------------------------------------
# Filtering helpers — deterministic, no LLM.
# --------------------------------------------------------------------------
_ADJACENT_LEVELS: dict[str, list[str]] = {
    "beginner": ["beginner", "intermediate"],
    "intermediate": ["beginner", "intermediate", "advanced"],
    "advanced": ["intermediate", "advanced"],
}


def _equipment_ok(template: dict, user_equipment: list[str]) -> bool:
    """Return True if the template's required equipment is satisfied by the user's."""
    if "full_gym" in user_equipment:
        return True
    required: list[str] = template.get("equipment_required") or []
    if not required:
        return True
    user_set = {e.lower() for e in user_equipment}
    return all(r.lower() in user_set for r in required)


def _contraindication_conflicts(template: dict, constraints: list[str]) -> bool:
    """Return True if the template has a contraindication matching any user constraint."""
    contras: list[str] = template.get("contraindications") or []
    if not contras or not constraints:
        return False
    constraint_keywords = {c.lower().replace("_", " ") for c in constraints}
    constraint_keywords.update({c.lower() for c in constraints})
    for contra in contras:
        contra_lower = contra.lower()
        for keyword in constraint_keywords:
            if keyword in contra_lower or contra_lower in keyword:
                return True
    return False


def _shortlist_templates(
    raw: list[dict],
    user_equipment: list[str],
    constraints: list[str],
    level: str,
) -> list[dict]:
    """Apply Python-side equipment and contraindication filters; level fallback if needed."""
    filtered = [
        t for t in raw
        if _equipment_ok(t, user_equipment) and not _contraindication_conflicts(t, constraints)
    ]

    # Level fallback: if nothing survived for the exact level, broaden to adjacent levels.
    if not filtered and level:
        adjacent = _ADJACENT_LEVELS.get(level, [level])
        filtered = [
            t for t in raw
            if t.get("level") in adjacent
            and _equipment_ok(t, user_equipment)
            and not _contraindication_conflicts(t, constraints)
        ]

    return filtered[:5]


# --------------------------------------------------------------------------
# Plan assembly helpers — deterministic, no LLM.
# --------------------------------------------------------------------------
def _load_plan_json(template: dict, selected_id: str) -> dict:
    """Load days + exercises from DB and build the plan_json structure."""
    days_rows = (
        _sb.table("workout_template_days")
        .select("*")
        .eq("template_id", selected_id)
        .order("day_number")
        .execute()
        .data
        or []
    )

    days = []
    for day in days_rows:
        ex_rows = (
            _sb.table("workout_template_exercises")
            .select("*, exercises(name, primary_muscle)")
            .eq("template_day_id", day["id"])
            .order("slot")
            .execute()
            .data
            or []
        )
        exercises = [
            {
                "name": (
                    (ex.get("exercises") or {}).get("name")
                    or ex.get("movement_pattern")
                    or "TBD"
                ),
                "sets": ex.get("sets"),
                "reps": ex.get("reps"),
                "rest_seconds": ex.get("rest_seconds"),
            }
            for ex in ex_rows
        ]
        days.append(
            {
                "day": day["day_number"],
                "focus": day.get("focus"),
                "exercises": exercises,
            }
        )

    return {
        "split": template.get("split_type"),
        "goal": template.get("goal"),
        "days": days,
    }


def _format_plan_reply(template: dict, plan_json: dict, reason: str) -> str:
    """Build a Telegram-friendly reply summarising the assigned plan."""
    lines = [f"Here's your assigned {template.get('template_name', 'plan')}:"]
    for day in plan_json.get("days", []):
        exercises_short = ", ".join(
            f"{ex['name']} ({ex.get('sets', '?')}x{ex.get('reps', '?')})"
            for ex in day.get("exercises", [])[:4]  # cap at 4 per day to stay concise
        )
        lines.append(f"Day {day['day']} – {day.get('focus') or 'Training'}: {exercises_short}")
    lines.append(f"\nSelected because: {reason}")
    reply = "\n".join(lines)
    # Trim to ~800 chars to stay within Telegram comfort zone.
    if len(reply) > 800:
        reply = reply[:797] + "..."
    return reply


# --------------------------------------------------------------------------
# The node.
# --------------------------------------------------------------------------
def plan_generator_node(state: State) -> dict:
    chat_id = state["chat_id"]
    profile: dict = state.get("profile") or {}

    goal = profile.get("goal", "")
    level = profile.get("level", "")
    days_per_week = profile.get("training_days") or profile.get("days_per_week") or 4
    equipment: list[str] = profile.get("equipment") or []
    constraints: list[str] = profile.get("constraints") or []
    priority_muscles: list[str] = profile.get("priority_muscles") or []

    # ------------------------------------------------------------------
    # Step B — Server-side Supabase filter.
    # ------------------------------------------------------------------
    query = _sb.table("workout_templates").select("*")
    if goal:
        query = query.eq("goal", goal)
    if level:
        query = query.eq("level", level)
    if days_per_week:
        query = query.eq("days_per_week", days_per_week)
    raw: list[dict] = (query.limit(20).execute().data or [])

    # ------------------------------------------------------------------
    # Step C — Python-side filter (equipment, contraindications, level fallback).
    # ------------------------------------------------------------------
    shortlisted = _shortlist_templates(raw, equipment, constraints, level)
    run_id = state.get("run_id", "??????")
    logger.info(
        "plan_generator: %d templates shortlisted for chat_id=%s",
        len(shortlisted),
        chat_id,
    )
    log_flow(run_id, "PLAN_GEN", f"shortlisted={len(shortlisted)} templates  user={goal}/{level}/{days_per_week}d/{'/'.join(equipment) or 'no-equip'}")

    # ------------------------------------------------------------------
    # Step D — No candidates: return a safe no-match reply.
    # ------------------------------------------------------------------
    if not shortlisted:
        logger.info("plan_generator: no_match for chat_id=%s", chat_id)
        log_flow(run_id, "PLAN_GEN", "no_match — no suitable template found")
        return {
            "reply": (
                f"I don't have a suitable workout template for your profile yet. "
                f"I need a {days_per_week}-day {level} {goal} plan compatible with "
                f"your equipment and constraints. I'll flag this for the team."
            ),
            "stage": "active",
        }

    # ------------------------------------------------------------------
    # Step E — LLM selection.
    # ------------------------------------------------------------------
    shortlist_text = "\n".join(
        f"ID: {t.get('id')}, Name: {t.get('template_name')}, "
        f"Split: {t.get('split_type')}, "
        f"Muscles: {t.get('target_muscles')}, "
        f"Contraindications: {t.get('contraindications')}"
        for t in shortlisted
    )

    profile_summary = (
        f"Goal: {goal or 'unspecified'}, "
        f"Level: {level or 'unspecified'}, "
        f"Days/week: {days_per_week}, "
        f"Equipment: {equipment or 'unspecified'}, "
        f"Priority muscles: {priority_muscles or 'none'}"
    )
    constraints_text = ", ".join(constraints) if constraints else "none"

    try:
        chain = _prompt | _llm.with_structured_output(WorkoutTemplateSelection)
        decision: WorkoutTemplateSelection = chain.invoke(
            {
                "profile_summary": profile_summary,
                "shortlist": shortlist_text,
                "constraints": constraints_text,
            }
        )
        logger.info(
            "plan_generator: action=%s template_id=%s",
            decision.action,
            decision.selected_template_id,
        )
        log_flow(run_id, "PLAN_GEN", f"action={decision.action}  template_id={decision.selected_template_id}")

        # ------------------------------------------------------------------
        # Step F — Clarify.
        # ------------------------------------------------------------------
        if decision.action == "clarify":
            question = (
                decision.clarify_question
                or "Could you share more about your training goals or available equipment?"
            )
            return {"reply": question, "stage": "active"}

        # ------------------------------------------------------------------
        # Step E (continued) — Validate the returned template ID.
        # ------------------------------------------------------------------
        shortlisted_ids = {str(t.get("id")) for t in shortlisted}
        if decision.action != "select" or decision.selected_template_id not in shortlisted_ids:
            logger.info(
                "plan_generator: LLM returned action=%s or unrecognised id=%s for chat_id=%s",
                decision.action,
                decision.selected_template_id,
                chat_id,
            )
            return {
                "reply": (
                    f"I don't have a suitable workout template for your profile yet. "
                    f"I need a {days_per_week}-day {level} {goal} plan compatible with "
                    f"your equipment and constraints. I'll flag this for the team."
                ),
                "stage": "active",
            }

        # ------------------------------------------------------------------
        # Step G — Build plan_json and save.
        # ------------------------------------------------------------------
        selected_id = decision.selected_template_id
        template = next(t for t in shortlisted if str(t.get("id")) == selected_id)

        plan_json = _load_plan_json(template, selected_id)

        # Deactivate previous active plans for this user.
        _sb.table("user_workout_plans").update({"status": "inactive"}).eq(
            "chat_id", chat_id
        ).eq("status", "active").execute()

        # Insert the new plan.
        _sb.table("user_workout_plans").insert(
            {
                "chat_id": chat_id,
                "template_id": selected_id,
                "status": "active",
                "profile_snapshot": profile,
                "selection_reason": decision.reason,
                "modifications": decision.modifications or [],
                "plan_json": plan_json,
            }
        ).execute()

        template_name = template.get("template_name", "?")
        log_flow(run_id, "PLAN_GEN", f"assigned \"{template_name}\"")
        reply_text = _format_plan_reply(template, plan_json, decision.reason or "")
        return {"reply": reply_text, "stage": "active"}

    except Exception:
        logger.error(
            "plan_generator: unexpected error for chat_id=%s", chat_id, exc_info=True
        )
        return {
            "reply": (
                "Sorry, I ran into a problem assigning your plan. "
                "Please try again in a moment."
            ),
            "stage": "active",
        }
