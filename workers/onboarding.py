"""
workers/onboarding.py — onboarding state machine.

Asks questions one at a time, parses answers (LLM for constrained fields),
then computes calorie/macro targets via Mifflin-St Jeor.
All state is stored in clients.onboarding_state jsonb.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

import settings
from db.client import get_client
from schemas import OnboardingParseDecision, State

_sb = get_client()

# ── LLM for constrained field parsing ────────────────────────────────────────
_CONSTRAINED: dict[str, list[str]] = {
    "sex":            ["male", "female"],
    "goal":           ["lose_weight", "maintain", "gain_weight", "build_muscle"],
    "training_level": ["beginner", "intermediate", "advanced"],
    "equipment":      ["bodyweight", "dumbbells", "home_gym", "full_gym"],
    "dietary_pref":   ["no_restriction", "vegetarian", "vegan", "keto", "other"],
}

_PROMPT = (Path(__file__).parent.parent / "prompts" / "onboarding_parser.md").read_text()

_parse_llm = ChatOpenAI(
    model=settings.MODEL_FAST,
    base_url=settings.GROQ_BASE_URL,
    api_key=settings.GROQ_API_KEY,
).with_structured_output(OnboardingParseDecision)


# ── Questions (field_name, prompt) ────────────────────────────────────────────
QUESTIONS: list[tuple[str, str]] = [
    ("name",               "Hi! I'm your FitAgent coach. Let's set you up.\nWhat's your name?"),
    ("age",                "Nice to meet you, {name}! How old are you?"),
    ("sex",                "Are you male or female? (Needed to calculate your calorie target.)"),
    ("weight_kg",          "What is your current weight in kg?"),
    ("height_cm",          "And your height in cm?"),
    ("goal",               "What is your main goal?\n• lose weight  • maintain  • gain weight  • build muscle"),
    ("training_level",     "How experienced are you?\n• beginner  • intermediate  • advanced"),
    ("training_days",      "How many days per week do you train? (e.g. 3)"),
    ("equipment",          "What equipment do you have?\n• bodyweight  • dumbbells  • home gym  • full gym"),
    ("dietary_pref",       "Any dietary preferences?\n• none  • vegetarian  • vegan  • keto  • other"),
    ("allergies",          "Any food allergies? (type 'none' if not applicable)"),
    ("medical_conditions", "Any medical conditions I should know about? (type 'none' if not applicable)"),
]
_TOTAL = len(QUESTIONS)


# ── Answer parser ─────────────────────────────────────────────────────────────
def _parse(field: str, raw: str) -> Any:
    """Return a typed value, or None if the input cannot be confidently parsed."""
    # Numeric fields: regex extraction; None on failure instead of 0
    if field in ("age", "training_days"):
        m = re.search(r"\d+", raw)
        return int(m.group()) if m else None
    if field in ("weight_kg", "height_cm"):
        m = re.search(r"[\d.]+", raw)
        return float(m.group()) if m else None

    # Constrained fields: delegate to LLM
    if field in _CONSTRAINED:
        allowed = _CONSTRAINED[field]
        decision: OnboardingParseDecision = _parse_llm.invoke([
            SystemMessage(content=_PROMPT),
            HumanMessage(content=f"field: {field}\nallowed: {allowed}\nuser_input: {raw}"),
        ])
        # Guard: only accept values that are actually in the allowed list
        return decision.value if decision.value in allowed else None

    # Free-text fields: always accept
    return raw.strip()


# ── Mifflin-St Jeor BMR → TDEE → macro split ─────────────────────────────────
def compute_targets(answers: dict) -> dict:
    weight = float(answers.get("weight_kg") or 70)
    height = float(answers.get("height_cm") or 170)
    age    = int(answers.get("age") or 30)
    sex    = str(answers.get("sex") or "male").lower()
    goal   = str(answers.get("goal") or "maintain").lower()
    days   = int(answers.get("training_days") or 3)

    bmr = 10 * weight + 6.25 * height - 5 * age + (5 if sex == "male" else -161)

    if days <= 1:   activity = 1.2
    elif days <= 3: activity = 1.375
    elif days <= 5: activity = 1.55
    else:           activity = 1.725

    tdee = bmr * activity
    if "lose"   in goal: cal = tdee - 500
    elif "gain" in goal: cal = tdee + 300
    else:                cal = tdee

    cal       = round(max(1200, cal))
    protein_g = round(weight * 2.0)
    fat_g     = round(cal * 0.25 / 9)
    carbs_g   = max(0, round((cal - protein_g * 4 - fat_g * 9) / 4))

    return {
        "target_calories":  cal,
        "target_protein_g": protein_g,
        "target_fat_g":     fat_g,
        "target_carbs_g":   carbs_g,
    }


# ── Node ──────────────────────────────────────────────────────────────────────
def onboarding_node(state: State) -> dict:
    chat_id = state["chat_id"]
    text    = (state.get("text") or "").strip()

    os_dict: dict = state.get("onboarding_state") or {}
    step    = int(os_dict.get("step", 0))
    answers = dict(os_dict.get("answers", {}))

    # Parse the answer to the previous question (if any)
    if step > 0 and text:
        field, _ = QUESTIONS[step - 1]
        parsed = _parse(field, text)

        if parsed is None:
            # Could not map input to a valid value — re-ask without advancing step
            _, question = QUESTIONS[step - 1]
            name = answers.get("name", "")
            base = question.format(name=name) if name else re.sub(r",?\s*\{name\}", "", question)
            reply = f"Sorry, I didn't quite get that. {base}"
            new_os = {"step": step, "answers": answers}
            _sb.table("clients").update(
                {"stage": "onboarding", "onboarding_state": new_os}
            ).eq("chat_id", chat_id).execute()
            return {"stage": "onboarding", "onboarding_state": new_os, "reply": reply}

        answers[field] = parsed

    # All questions answered → compute targets and complete onboarding
    if len(answers) >= _TOTAL:
        targets = compute_targets(answers)
        profile = {**answers, **targets}
        _sb.table("clients").update(
            {"stage": "active", "profile": profile, "onboarding_state": None}
        ).eq("chat_id", chat_id).execute()
        name  = answers.get("name", "there")
        reply = (
            f"You're all set, {name}! Here are your daily targets:\n"
            f"Calories: {targets['target_calories']} kcal\n"
            f"Protein:  {targets['target_protein_g']}g\n"
            f"Fat:      {targets['target_fat_g']}g\n"
            f"Carbs:    {targets['target_carbs_g']}g\n\n"
            "Just tell me what you eat and I'll track it for you!"
        )
        return {
            "stage": "active",
            "profile": profile,
            "onboarding_state": None,
            "reply": reply,
        }

    # Ask the current question
    field, question = QUESTIONS[step]
    name  = answers.get("name", "")
    reply = question.format(name=name) if name else re.sub(r",?\s*\{name\}", "", question)

    new_os = {"step": step + 1, "answers": answers}
    _sb.table("clients").update(
        {"stage": "onboarding", "onboarding_state": new_os}
    ).eq("chat_id", chat_id).execute()

    return {"stage": "onboarding", "onboarding_state": new_os, "reply": reply}
