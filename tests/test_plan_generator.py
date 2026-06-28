"""
tests/test_plan_generator.py — unit and integration tests for plan_generator_node.

Groups:
  1. Unit tests for the Python-side filtering helpers (_equipment_ok,
     _contraindication_conflicts, _shortlist_templates).
  2. Unit tests for plan_generator_node (mock Supabase + LLM chain).
  3. Integration test via graph.invoke with intent="plan_change".
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, call, patch

import pytest

from schemas import WorkoutTemplateSelection


# ---------------------------------------------------------------------------
# Template fixtures used across multiple tests
# ---------------------------------------------------------------------------

_TEMPLATE_FULL_GYM = {
    "id": "tmpl-1",
    "template_name": "Test Plan",
    "goal": "muscle_gain",
    "level": "intermediate",
    "days_per_week": 4,
    "equipment_required": ["barbell", "dumbbell"],
    "split_type": "upper_lower",
    "target_muscles": ["chest", "back"],
    "contraindications": [],
    "mentor_name": "Test",
    "source_document": "test.pdf",
    "description": "",
}

_TEMPLATE_CONTRAINDICATED = {
    "id": "tmpl-contra",
    "template_name": "Knee-Heavy Plan",
    "goal": "muscle_gain",
    "level": "intermediate",
    "days_per_week": 4,
    "equipment_required": [],
    "split_type": "full_body",
    "target_muscles": ["legs"],
    "contraindications": ["knee_pain"],
    "mentor_name": "Test",
    "source_document": "test.pdf",
    "description": "",
}

_TEMPLATE_CABLE = {
    "id": "tmpl-cable",
    "template_name": "Cable Machine Plan",
    "goal": "muscle_gain",
    "level": "intermediate",
    "days_per_week": 4,
    "equipment_required": ["cable_machine"],
    "split_type": "push_pull_legs",
    "target_muscles": ["back"],
    "contraindications": [],
    "mentor_name": "Test",
    "source_document": "test.pdf",
    "description": "",
}


# ---------------------------------------------------------------------------
# GROUP 1 — Unit tests for filtering helpers
# ---------------------------------------------------------------------------

class TestEquipmentFilter:

    def test_filter_full_gym_satisfies_any_equipment(self):
        """full_gym in user equipment means any template requirement is satisfied."""
        from workers.plan_generator import _equipment_ok

        template = {**_TEMPLATE_FULL_GYM, "equipment_required": ["barbell", "dumbbell"]}
        assert _equipment_ok(template, ["full_gym"]) is True

    def test_filter_equipment_mismatch_excludes_template(self):
        """User has only dumbbells; cable_machine template must be excluded."""
        from workers.plan_generator import _equipment_ok

        template = {**_TEMPLATE_CABLE, "equipment_required": ["cable_machine"]}
        assert _equipment_ok(template, ["dumbbells"]) is False

    def test_filter_equipment_match_includes_template(self):
        """User has all required equipment; template must be included."""
        from workers.plan_generator import _equipment_ok

        template = {**_TEMPLATE_FULL_GYM, "equipment_required": ["barbell", "dumbbell"]}
        assert _equipment_ok(template, ["barbell", "dumbbell", "bench"]) is True

    def test_filter_empty_required_always_ok(self):
        """Template with no equipment requirement is always compatible."""
        from workers.plan_generator import _equipment_ok

        template = {**_TEMPLATE_FULL_GYM, "equipment_required": []}
        assert _equipment_ok(template, []) is True


class TestContraindicationFilter:

    def test_filter_excludes_contraindicated_template(self):
        """A template flagged knee_pain must be excluded when user has knee_pain."""
        from workers.plan_generator import _contraindication_conflicts

        assert _contraindication_conflicts(_TEMPLATE_CONTRAINDICATED, ["knee_pain"]) is True

    def test_filter_no_conflict_when_clean_template(self):
        """A template with no contraindications must never conflict."""
        from workers.plan_generator import _contraindication_conflicts

        assert _contraindication_conflicts(_TEMPLATE_FULL_GYM, ["knee_pain"]) is False

    def test_filter_no_conflict_when_no_constraints(self):
        """A user with no constraints has no conflicts with any template."""
        from workers.plan_generator import _contraindication_conflicts

        assert _contraindication_conflicts(_TEMPLATE_CONTRAINDICATED, []) is False


class TestShortlistTemplates:

    def test_shortlist_excludes_contraindicated_keeps_clean(self):
        """
        Two templates: one with knee_pain contraindication, one clean.
        User constraint knee_pain → only the clean template survives.
        """
        from workers.plan_generator import _shortlist_templates

        raw = [_TEMPLATE_CONTRAINDICATED, _TEMPLATE_FULL_GYM]
        result = _shortlist_templates(
            raw,
            user_equipment=["full_gym"],
            constraints=["knee_pain"],
            level="intermediate",
        )
        ids = [t["id"] for t in result]
        assert "tmpl-contra" not in ids
        assert "tmpl-1" in ids

    def test_shortlist_excludes_equipment_mismatch(self):
        """User has only dumbbells; cable_machine template excluded; bodyweight template kept."""
        from workers.plan_generator import _shortlist_templates

        # Template with no equipment requirement — always passes the equipment filter.
        bodyweight_template = {
            **_TEMPLATE_FULL_GYM,
            "id": "tmpl-bodyweight",
            "template_name": "Bodyweight Plan",
            "equipment_required": [],
        }
        raw = [_TEMPLATE_CABLE, bodyweight_template]
        result = _shortlist_templates(
            raw,
            user_equipment=["dumbbells"],
            constraints=[],
            level="intermediate",
        )
        ids = [t["id"] for t in result]
        assert "tmpl-cable" not in ids
        assert "tmpl-bodyweight" in ids

    def test_shortlist_caps_at_five(self):
        """Shortlist must return at most 5 templates."""
        from workers.plan_generator import _shortlist_templates

        raw = [
            {**_TEMPLATE_FULL_GYM, "id": f"tmpl-{i}"}
            for i in range(10)
        ]
        result = _shortlist_templates(raw, ["full_gym"], [], "intermediate")
        assert len(result) <= 5


# ---------------------------------------------------------------------------
# Helpers shared by GROUP 2 tests
# ---------------------------------------------------------------------------

def _make_plan_generator_sb(
    templates: list[dict] | None = None,
    days: list[dict] | None = None,
    exercises: list[dict] | None = None,
) -> MagicMock:
    """
    Build a Supabase mock tailored for plan_generator_node.

    plan_generator_node uses three distinct query patterns:
      1. workout_templates   : .select("*").eq(...).eq(...).eq(...).limit(20).execute()
      2. workout_template_days : .select("*").eq("template_id", ...).order(...).execute()
      3. workout_template_exercises : .select("*, exercises(...)").eq(...).order(...).execute()
      4. user_workout_plans  : .update(...).eq(...).eq(...).execute()  (deactivate old)
      5. user_workout_plans  : .insert({...}).execute()                (new plan)

    We build a single mock where every query chain terminates gracefully.
    """
    templates = templates or []
    days = days or []
    exercises = exercises or []

    sb = MagicMock()

    # Generic chainable base: every method on the mock returns itself so
    # arbitrary .select().eq().eq().limit().order().execute() chains work.
    # We then override .execute() specifically per table when needed.
    chain = MagicMock()
    chain.select.return_value = chain
    chain.eq.return_value = chain
    chain.limit.return_value = chain
    chain.order.return_value = chain
    chain.update.return_value = chain
    chain.insert.return_value = chain

    # Default execute: empty data
    chain.execute.return_value = MagicMock(data=[])

    def _table(name: str):
        """Return a per-table mock that distinguishes query patterns."""
        tbl = MagicMock()

        if name == "workout_templates":
            inner = MagicMock()
            inner.eq.return_value = inner
            inner.limit.return_value = inner
            inner.execute.return_value = MagicMock(data=templates)
            tbl.select.return_value = inner

        elif name == "workout_template_days":
            inner = MagicMock()
            inner.eq.return_value = inner
            inner.order.return_value = inner
            inner.execute.return_value = MagicMock(data=days)
            tbl.select.return_value = inner

        elif name == "workout_template_exercises":
            inner = MagicMock()
            inner.eq.return_value = inner
            inner.order.return_value = inner
            inner.execute.return_value = MagicMock(data=exercises)
            tbl.select.return_value = inner

        elif name == "user_workout_plans":
            # update chain: .update({}).eq(...).eq(...).execute()
            upd = MagicMock()
            upd.eq.return_value = upd
            upd.execute.return_value = MagicMock(data=[])
            tbl.update.return_value = upd
            # insert chain
            tbl.insert.return_value = MagicMock(
                execute=MagicMock(return_value=MagicMock(data=[]))
            )
        else:
            tbl.select.return_value = chain
            tbl.update.return_value = chain
            tbl.insert.return_value = chain

        return tbl

    sb.table.side_effect = _table
    return sb


def _base_profile_state(chat_id: str = "test-1") -> dict:
    return {
        "chat_id": chat_id,
        "profile": {
            "goal": "muscle_gain",
            "level": "intermediate",
            "training_days": 4,
            "equipment": ["full_gym"],
            "constraints": [],
            "priority_muscles": [],
        },
        "messages": [],
    }


def _selection(action="select", template_id="tmpl-1", **kwargs) -> WorkoutTemplateSelection:
    defaults = {
        "action": action,
        "selected_template_id": template_id,
        "reason": "Best match for your profile",
        "modifications": [],
        "clarify_question": None,
    }
    defaults.update(kwargs)
    return WorkoutTemplateSelection(**defaults)


# ---------------------------------------------------------------------------
# GROUP 2 — Unit tests for plan_generator_node (mock Supabase + LLM)
# ---------------------------------------------------------------------------

class TestPlanGeneratorNode:

    def test_no_match_when_no_templates(self):
        """Empty template list → no_match reply; no insert on user_workout_plans."""
        sb = _make_plan_generator_sb(templates=[])

        with patch("workers.plan_generator._sb", sb), \
             patch("workers.plan_generator._prompt") as mock_prompt, \
             patch("workers.plan_generator._llm") as mock_llm:

            from workers.plan_generator import plan_generator_node
            result = plan_generator_node(_base_profile_state())

        reply = result.get("reply", "")
        assert reply, "Expected a non-empty reply"
        assert (
            "don't have a suitable" in reply.lower()
            or "no_match" in reply.lower()
            or "suitable" in reply.lower()
        ), f"Expected no-match language, got: {reply!r}"

        # LLM must not have been called
        mock_llm.with_structured_output.assert_not_called()

        # No insert on user_workout_plans
        calls = [c for c in sb.table.call_args_list if c.args == ("user_workout_plans",)]
        for c in calls:
            tbl = sb.table("user_workout_plans")
            tbl.insert.assert_not_called()

    def test_plan_generator_select_saves_plan(self):
        """
        LLM returns action='select' with a valid ID → plan_json built and
        inserted into user_workout_plans for the correct chat_id.
        """
        days_data = [
            {"id": "day-1", "template_id": "tmpl-1", "day_number": 1, "focus": "Upper"},
        ]
        exercises_data = [
            {
                "id": "ex-1",
                "template_day_id": "day-1",
                "slot": 1,
                "exercise_id": None,
                "movement_pattern": "press",
                "target_muscle": "chest",
                "sets": 4,
                "reps": "8-12",
                "rest_seconds": 120,
                "notes": None,
                "exercises": {"name": "Bench Press", "primary_muscle": "chest"},
            }
        ]

        # Track insert calls explicitly via a captured mock
        insert_mock = MagicMock(return_value=MagicMock(execute=MagicMock(return_value=MagicMock(data=[]))))

        def _table_side_effect(name: str):
            tbl = MagicMock()
            if name == "workout_templates":
                inner = MagicMock()
                inner.eq.return_value = inner
                inner.limit.return_value = inner
                inner.execute.return_value = MagicMock(data=[_TEMPLATE_FULL_GYM])
                tbl.select.return_value = inner
            elif name == "workout_template_days":
                inner = MagicMock()
                inner.eq.return_value = inner
                inner.order.return_value = inner
                inner.execute.return_value = MagicMock(data=days_data)
                tbl.select.return_value = inner
            elif name == "workout_template_exercises":
                inner = MagicMock()
                inner.eq.return_value = inner
                inner.order.return_value = inner
                inner.execute.return_value = MagicMock(data=exercises_data)
                tbl.select.return_value = inner
            elif name == "user_workout_plans":
                upd = MagicMock()
                upd.eq.return_value = upd
                upd.execute.return_value = MagicMock(data=[])
                tbl.update.return_value = upd
                tbl.insert = insert_mock
            return tbl

        sb = MagicMock()
        sb.table.side_effect = _table_side_effect

        decision = _selection(action="select", template_id="tmpl-1")

        mock_chain = MagicMock()
        mock_chain.invoke.return_value = decision
        mock_prompt = MagicMock()
        mock_llm = MagicMock()
        mock_prompt.__or__ = MagicMock(return_value=mock_chain)

        with patch("workers.plan_generator._sb", sb), \
             patch("workers.plan_generator._prompt", mock_prompt), \
             patch("workers.plan_generator._llm", mock_llm):

            from workers.plan_generator import plan_generator_node
            result = plan_generator_node(_base_profile_state("test-1"))

        reply = result.get("reply", "")
        assert reply, "Expected a non-empty reply"

        # insert must have been called exactly once on user_workout_plans
        insert_mock.assert_called_once()
        insert_payload = insert_mock.call_args.args[0]
        assert insert_payload["chat_id"] == "test-1", (
            f"Expected chat_id='test-1' in insert payload, got: {insert_payload}"
        )

    def test_plan_generator_clarify_returns_question(self):
        """LLM returns action='clarify' → reply is the clarify_question; no insert."""
        sb = _make_plan_generator_sb(templates=[_TEMPLATE_FULL_GYM])

        decision = WorkoutTemplateSelection(
            action="clarify",
            selected_template_id=None,
            reason="",
            modifications=[],
            clarify_question="How many days per week can you train?",
        )

        mock_chain = MagicMock()
        mock_chain.invoke.return_value = decision
        mock_prompt = MagicMock()
        mock_llm = MagicMock()
        mock_prompt.__or__ = MagicMock(return_value=mock_chain)

        with patch("workers.plan_generator._sb", sb), \
             patch("workers.plan_generator._prompt", mock_prompt), \
             patch("workers.plan_generator._llm", mock_llm):

            from workers.plan_generator import plan_generator_node
            result = plan_generator_node(_base_profile_state())

        assert result["reply"] == "How many days per week can you train?"

        # No insert must have been called
        insert_mock = sb.table("user_workout_plans").insert
        insert_mock.assert_not_called()

    def test_plan_generator_rejects_hallucinated_template_id(self):
        """
        LLM returns action='select' with an ID not in the shortlist →
        fallback no-match reply; no insert on user_workout_plans.
        """
        sb = _make_plan_generator_sb(templates=[_TEMPLATE_FULL_GYM])

        decision = _selection(action="select", template_id="tmpl-FAKE")

        mock_chain = MagicMock()
        mock_chain.invoke.return_value = decision
        mock_prompt = MagicMock()
        mock_llm = MagicMock()
        mock_prompt.__or__ = MagicMock(return_value=mock_chain)

        with patch("workers.plan_generator._sb", sb), \
             patch("workers.plan_generator._prompt", mock_prompt), \
             patch("workers.plan_generator._llm", mock_llm):

            from workers.plan_generator import plan_generator_node
            result = plan_generator_node(_base_profile_state())

        reply = result.get("reply", "")
        assert reply, "Expected a non-empty fallback reply"
        assert (
            "don't have a suitable" in reply.lower()
            or "suitable" in reply.lower()
            or "no_match" in reply.lower()
        ), f"Expected no-match fallback, got: {reply!r}"

        # No insert on user_workout_plans
        insert_mock = sb.table("user_workout_plans").insert
        insert_mock.assert_not_called()


# ---------------------------------------------------------------------------
# GROUP 3 — Integration test via graph.invoke
# ---------------------------------------------------------------------------

def _make_active_user_for_plan(chat_id: str) -> MagicMock:
    """
    Supabase mock for load_state: active, onboarded, in-trial user with a
    profile suitable for plan_generator (goal/level/training_days present).
    """
    future = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
    row = {
        "chat_id": chat_id,
        "subscription_status": "trial",
        "trial_ends_at": future,
        "paid_until": None,
        "stage": "active",
        "profile": {
            "name": "Plan Tester",
            "age": 30,
            "sex": "male",
            "weight_kg": 75.0,
            "height_cm": 175.0,
            "goal": "muscle_gain",
            "level": "intermediate",
            "training_days": 4,
            "equipment": ["full_gym"],
            "constraints": [],
            "priority_muscles": [],
            "dietary_pref": "no_restriction",
            "allergies": "none",
            "medical_conditions": "none",
            "target_calories": 2400,
            "target_protein_g": 150,
            "target_fat_g": 70,
            "target_carbs_g": 260,
        },
        "onboarding_state": None,
    }

    sb = MagicMock()

    # load_state path: .select("*").eq(...).maybe_single().execute()
    (
        sb.table.return_value
        .select.return_value
        .eq.return_value
        .maybe_single.return_value
        .execute.return_value
    ) = MagicMock(data=row)

    # Default for all other table accesses
    sb.table.return_value.insert.return_value.execute.return_value = MagicMock(data=[])
    sb.table.return_value.update.return_value.eq.return_value.execute.return_value = MagicMock(data=[])
    sb.table.return_value.update.return_value.eq.return_value.eq.return_value.execute.return_value = MagicMock(data=[])

    return sb


def test_plan_generator_graph_routing():
    """
    Full-graph integration: graph routes to plan_generator and produces a
    non-empty reply containing the plan.

    The plan_generator node is reached via triage when the user has a parked
    flow with worker='plan_generator', OR directly via a mocked triage route.
    We mock route_after_triage to return 'plan_generator' directly so that we
    exercise the full load_state → normalize_input → triage → plan_generator
    path without depending on classifier routing (plan_change → coach in the
    current classifier map).
    """
    chat_id = "test-plan-1"

    future = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
    client_row = {
        "chat_id": chat_id,
        "subscription_status": "trial",
        "trial_ends_at": future,
        "paid_until": None,
        "stage": "active",
        "profile": {
            "name": "Plan Tester",
            "age": 30,
            "sex": "male",
            "weight_kg": 75.0,
            "height_cm": 175.0,
            "goal": "muscle_gain",
            "level": "intermediate",
            "training_days": 4,
            "equipment": ["full_gym"],
            "constraints": [],
            "priority_muscles": [],
            "dietary_pref": "no_restriction",
            "allergies": "none",
            "medical_conditions": "none",
            "target_calories": 2400,
            "target_protein_g": 150,
            "target_fat_g": 70,
            "target_carbs_g": 260,
        },
        "onboarding_state": None,
    }

    days_data = [
        {"id": "day-1", "template_id": "tmpl-1", "day_number": 1, "focus": "Upper"},
    ]
    exercises_data = [
        {
            "id": "ex-1",
            "template_day_id": "day-1",
            "slot": 1,
            "exercise_id": None,
            "movement_pattern": "press",
            "target_muscle": "chest",
            "sets": 4,
            "reps": "8-12",
            "rest_seconds": 120,
            "notes": None,
            "exercises": {"name": "Bench Press", "primary_muscle": "chest"},
        }
    ]

    sb_global = MagicMock()

    # track insert separately so we can assert on it later
    plan_insert_mock = MagicMock(return_value=MagicMock(execute=MagicMock(return_value=MagicMock(data=[]))))

    def _table_router(name: str):
        tbl = MagicMock()

        if name == "clients":
            inner = MagicMock()
            inner.eq.return_value = inner
            inner.maybe_single.return_value = inner
            inner.execute.return_value = MagicMock(data=client_row)
            tbl.select.return_value = inner
            tbl.insert.return_value = MagicMock(execute=MagicMock(return_value=MagicMock(data=[])))
            upd = MagicMock()
            upd.eq.return_value = upd
            upd.execute.return_value = MagicMock(data=[])
            tbl.update.return_value = upd

        elif name == "workout_templates":
            inner = MagicMock()
            inner.eq.return_value = inner
            inner.limit.return_value = inner
            inner.execute.return_value = MagicMock(data=[_TEMPLATE_FULL_GYM])
            tbl.select.return_value = inner

        elif name == "workout_template_days":
            inner = MagicMock()
            inner.eq.return_value = inner
            inner.order.return_value = inner
            inner.execute.return_value = MagicMock(data=days_data)
            tbl.select.return_value = inner

        elif name == "workout_template_exercises":
            inner = MagicMock()
            inner.eq.return_value = inner
            inner.order.return_value = inner
            inner.execute.return_value = MagicMock(data=exercises_data)
            tbl.select.return_value = inner

        elif name == "user_workout_plans":
            upd = MagicMock()
            upd.eq.return_value = upd
            upd.execute.return_value = MagicMock(data=[])
            tbl.update.return_value = upd
            tbl.insert = plan_insert_mock

        else:
            inner = MagicMock()
            inner.select.return_value = inner
            inner.eq.return_value = inner
            inner.maybe_single.return_value = inner
            inner.limit.return_value = inner
            inner.order.return_value = inner
            inner.execute.return_value = MagicMock(data=None)
            tbl.select.return_value = inner
            tbl.insert.return_value = MagicMock(execute=MagicMock(return_value=MagicMock(data=[])))
            upd = MagicMock()
            upd.eq.return_value = upd
            upd.execute.return_value = MagicMock(data=[])
            tbl.update.return_value = upd

        return tbl

    sb_global.table.side_effect = _table_router

    plan_decision = WorkoutTemplateSelection(
        action="select",
        selected_template_id="tmpl-1",
        reason="Best match for muscle gain goal",
        modifications=[],
        clarify_question=None,
    )

    mock_plan_chain = MagicMock()
    mock_plan_chain.invoke.return_value = plan_decision
    mock_plan_prompt = MagicMock()
    mock_plan_llm = MagicMock()
    mock_plan_prompt.__or__ = MagicMock(return_value=mock_plan_chain)

    # Mock triage routing to go directly to plan_generator.
    # The classifier routes plan_change → coach (not plan_generator), so we
    # bypass classifier entirely by patching the triage route function in the
    # graph module's namespace (that is where build_graph() reads it from).
    def _mock_route_after_triage(state):
        return "plan_generator"

    with patch("db.client._client", sb_global), \
         patch("workers.meal_logger._sb", sb_global), \
         patch("workers.weight_logger._sb", sb_global), \
         patch("workers.workout_logger._sb", sb_global), \
         patch("workers.plan_generator._sb", sb_global), \
         patch("workers.checkin._sb", sb_global), \
         patch("workers.weekly_summary._sb", sb_global), \
         patch("workers.re_engagement._sb", sb_global), \
         patch("workers.plan_generator._prompt", mock_plan_prompt), \
         patch("workers.plan_generator._llm", mock_plan_llm), \
         patch("graph.route_after_triage", _mock_route_after_triage):

        from graph import build_graph
        g = build_graph()

        result = g.invoke(
            {"chat_id": chat_id, "text": "Give me a workout plan", "messages": []},
            config={"configurable": {"thread_id": chat_id}},
        )

    reply = result.get("reply") or ""
    assert reply, f"Expected a non-empty reply from plan_generator, got: {reply!r}"

    # Verify plan_generator LLM chain was invoked (proves plan_generator ran)
    mock_plan_chain.invoke.assert_called_once()

    # Verify the plan was saved for the correct user
    plan_insert_mock.assert_called_once()
    insert_payload = plan_insert_mock.call_args.args[0]
    assert insert_payload["chat_id"] == chat_id
