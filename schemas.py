"""
schemas.py — the typed contracts for the FitAgent graph.

Two things live here:
  1. State        — the shared "notebook" every node reads from and writes to.
  2. MealDecision — what Gemini is FORCED to return. Gemini decides WHAT to do;
                    the node code does the DOING. Gemini never touches the DB.
"""
from __future__ import annotations

import operator
from typing import Annotated, Any, Literal, Optional, TypedDict

from pydantic import BaseModel, Field


# --------------------------------------------------------------------------
# Shared graph state — the notebook that flows through every node.
# `total=False` means every field is optional; nodes fill in what they touch.
# --------------------------------------------------------------------------
class State(TypedDict, total=False):
    chat_id: str                       # Telegram chat id == our user identity (no auth)
    run_id: str                        # short random ID for log tracing; set once in telegram_in.py
    stage: str                         # new | onboarding | active | awaiting_meal_confirm | awaiting_weight_confirm | awaiting_workout_confirm
    text: Optional[str]                # incoming text, if any
    image_b64: Optional[str]           # incoming food photo as base64, if any
    audio_b64: Optional[str]           # incoming voice note as base64; cleared by normalize_input
    profile: Optional[dict[str, Any]]  # loaded from the clients table
    subscription_ok: bool              # set by load_state; gates checked in M2+
    pending: Optional[dict[str, Any]]  # parked multi-turn flow payload; set by workers in M1+
    intent: Optional[str]              # set by classifier in M1+; read by routing gate
    onboarding_state: Optional[dict[str, Any]]  # tracks step and answers during onboarding
    cron_trigger: Optional[str]              # "checkin" | "weekly_summary" | "re_engagement"; set by scheduler
    reply: Optional[str]               # outgoing message — set by the worker
    messages: Annotated[list[dict[str, Any]], operator.add]   # optional convo trail


# --------------------------------------------------------------------------
# meal_logger decision schema — Gemini's structured output.
# --------------------------------------------------------------------------
class FoodItem(BaseModel):
    name: str = Field(description="Food name, e.g. 'roti' or 'dal'")
    quantity: str = Field(description="Portion as understood, e.g. '2 pieces', '1 bowl'")
    calories: float = Field(description="Estimated kcal for THIS item at THIS quantity")
    protein_g: float
    carbs_g: float
    fat_g: float
    # Pragmatic micros — estimate when reasonably inferable, else leave null.
    # Photo estimates are rough; the system labels them low-confidence.
    fiber_g: Optional[float] = Field(default=None, description="Dietary fibre (g), if estimable")
    sugar_g: Optional[float] = Field(default=None, description="Sugars (g), if estimable")
    sodium_mg: Optional[float] = Field(default=None, description="Sodium (mg), if estimable")
    sat_fat_g: Optional[float] = Field(default=None, description="Saturated fat (g), if estimable")
    calcium_mg: Optional[float] = Field(default=None, description="Calcium (mg), if clearly inferable")
    iron_mg: Optional[float] = Field(default=None, description="Iron (mg), if clearly inferable")


class MealDecision(BaseModel):
    """Gemini returns one of these. The node executes it; Gemini never writes."""

    action: Literal["insert", "update", "clarify"] = Field(
        description=(
            "insert = a new, separate meal; "
            "update = a correction to a meal already logged today; "
            "clarify = genuinely unsure which of the two it is"
        )
    )
    foods: list[FoodItem] = Field(default_factory=list)
    meal_label: Optional[str] = Field(
        default=None, description="breakfast | lunch | dinner | snack, if inferable"
    )
    confidence: Literal["high", "medium", "low"] = Field(
        description="low when portions are guessed from a photo or vague text"
    )
    target_log_id: Optional[str] = Field(
        default=None, description="When action=update, the log_id of the meal to amend"
    )
    clarify_question: Optional[str] = Field(
        default=None, description="When action=clarify, a short specific question to ask"
    )


# --------------------------------------------------------------------------
# Classifier intent schema
# --------------------------------------------------------------------------
class IntentClassification(BaseModel):
    intent: Literal[
        "log_meal", "log_weight", "log_workout",
        "coaching", "plan_change", "progress", "checkin_reply",
        "red_flag", "out_of_scope",
    ] = Field(description="One intent label for the user's message")


# --------------------------------------------------------------------------
# weight_logger decision schema
# --------------------------------------------------------------------------
class WeightDecision(BaseModel):
    """Gemini returns one of these. Code executes; Gemini never writes."""

    action: Literal["insert", "update", "clarify"] = Field(
        description=(
            "insert = new weight reading; "
            "update = correction to today's reading; "
            "clarify = genuinely unsure"
        )
    )
    weight_kg: Optional[float] = Field(
        default=None, description="Numeric weight value converted to kg"
    )
    unit: Literal["kg", "lbs"] = Field(
        default="kg", description="Unit as stated by the user"
    )
    confidence: Literal["high", "medium", "low"]
    target_log_id: Optional[str] = Field(
        default=None, description="When action=update, the log_id to amend"
    )
    clarify_question: Optional[str] = Field(
        default=None, description="When action=clarify, a short question to ask"
    )


# --------------------------------------------------------------------------
# workout_logger decision schema
# --------------------------------------------------------------------------
class ExerciseSet(BaseModel):
    exercise: str = Field(description="Exercise name, e.g. 'Bench Press'")
    sets: Optional[int] = Field(default=None, description="Number of sets")
    reps: Optional[int] = Field(default=None, description="Reps per set")
    weight_kg: Optional[float] = Field(
        default=None, description="Load per set in kg; None for bodyweight"
    )
    notes: Optional[str] = Field(default=None, description="Any extra notes")


class WorkoutDecision(BaseModel):
    """Gemini returns one of these. Code executes; Gemini never writes."""

    action: Literal["new_session", "edit_set", "clarify"] = Field(
        description=(
            "new_session = log a new workout; "
            "edit_set = correct an exercise in today's workout; "
            "clarify = genuinely unsure"
        )
    )
    exercises: list[ExerciseSet] = Field(default_factory=list)
    session_label: Optional[str] = Field(
        default=None, description="e.g. 'push day', 'leg day', 'morning run'"
    )
    target_log_id: Optional[str] = Field(
        default=None, description="When action=edit_set, the log_id to amend"
    )
    confidence: Literal["high", "medium", "low"]
    clarify_question: Optional[str] = Field(
        default=None, description="When action=clarify, a short question to ask"
    )


# --------------------------------------------------------------------------
# Memory schemas — memory_writer decision output
# --------------------------------------------------------------------------
class MemoryItem(BaseModel):
    """One durable preference or fact to store for this user."""

    type: Literal[
        "training_pref", "nutrition_pref", "constraint", "coaching_style", "context"
    ] = Field(description=(
        "training_pref = persistent training preference or aversion; "
        "nutrition_pref = dietary preference or eating pattern; "
        "constraint = physical limitation affecting programming; "
        "coaching_style = how the user prefers to be coached; "
        "context = lifestyle context affecting recommendations"
    ))
    value: str = Field(
        description="The learned fact, concise (1-2 sentences). "
                    "If an item of this type already exists, produce a MERGED value "
                    "that incorporates both old and new information."
    )
    updated_at: str = Field(default='', description="ISO timestamp; set by code, not LLM")


class MemoryWriteDecision(BaseModel):
    """LLM proposes items; code writes to the store. LLM never writes directly."""

    items: list[MemoryItem] = Field(
        default_factory=list,
        description=(
            "Durable preferences to store/update. "
            "Empty list if nothing in this turn is worth remembering."
        ),
    )


# --------------------------------------------------------------------------
# Onboarding field parser schema — LLM maps free text to a constrained value.
# --------------------------------------------------------------------------
class OnboardingParseDecision(BaseModel):
    """LLM maps free text to a constrained field value, or null if unclear."""

    value: Optional[str] = Field(
        default=None,
        description=(
            "The exact option from the allowed list that best matches the user's "
            "input. Return null if the input cannot be confidently mapped to any option."
        ),
    )


# --------------------------------------------------------------------------
# plan_generator schemas — template selection decision output
# --------------------------------------------------------------------------
class WorkoutTemplateOption(BaseModel):
    """A shortlisted template the LLM may select from."""
    template_id: str
    template_name: str
    reason_summary: str


class WorkoutTemplateSelection(BaseModel):
    """Structured decision from the plan_generator LLM call."""
    action: Literal["select", "no_match", "clarify"]
    selected_template_id: str | None = None
    reason: str
    modifications: list[str] = Field(default_factory=list)
    clarify_question: str | None = None
