from __future__ import annotations

import logging
import os

from langgraph.graph import END, START, StateGraph

import settings
from agents.nutrition_agent import nutrition_agent_node
from agents.training_agent import training_agent_node
from channel.telegram_out import reply_formatter_node
from entry.classifier import classifier_node, route_after_classifier
from entry.load_state import load_state_node
from entry.normalize_input import normalize_input_node
from entry.triage import route_after_triage, triage_node
from schemas import State
from workers.checkin import checkin_node
from workers.coach import coach_node
from workers.meal_logger import meal_logger_node
from workers.memory_writer import memory_writer_node
from workers.onboarding import onboarding_node
from workers.out_of_scope import out_of_scope_node
from workers.payment_required import payment_required_node
from workers.re_engagement import re_engagement_node
from workers.red_flag import red_flag_node
from workers.weekly_summary import weekly_summary_node
from workers.weight_logger import weight_logger_node
from workers.plan_generator import plan_generator_node
from workers.workout_logger import workout_logger_node

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Context trimming — keeps the messages list bounded to avoid runaway context.
# AgentState has a `messages` field (Annotated[list[dict], operator.add]).
# ---------------------------------------------------------------------------
_MAX_CTX = int(os.getenv("MAX_CONTEXT_MESSAGES", "10"))


def trim_context_node(state: State) -> dict:
    # `messages` uses an additive reducer (operator.add), so returning the list
    # here would APPEND (and duplicate), not replace — we cannot shrink it from
    # a node return. Conversation context is therefore bounded at READ time in
    # utils.history.recent_lc_history (HISTORY_WINDOW). Kept as a no-op hook.
    return {}


# ---------------------------------------------------------------------------
# Preference-signal routing — runs memory_writer after loggers only when the
# user's message expresses a durable preference, not a one-off log entry.
# ---------------------------------------------------------------------------
_PREF_SIGNALS = frozenset([
    "don't like", "dont like", "i avoid", "i hate",
    "i never eat", "i prefer", "i always eat", "i love eating",
    "allergic to", "intolerant to", "vegetarian", "vegan",
    "gluten free", "dairy free", "nut allergy",
    "i dislike", "my favourite", "my favorite",
])


# Coaching-class intents whose turns are always worth consolidating to memory,
# even without a preference keyword (FR-6.2). All three route to `coach`.
_MEMORY_INTENTS = frozenset({"coaching", "progress", "checkin_reply"})


def _should_run_memory_writer(state: State) -> str:
    """Route to memory_writer when the turn is worth consolidating: a
    coaching-class intent (coaching/progress/checkin_reply) OR a durable
    preference keyword. One-off logs with neither go straight to END."""
    if state.get("intent") in _MEMORY_INTENTS:
        return "memory_writer"
    txt = (state.get("text") or "").lower()
    if any(sig in txt for sig in _PREF_SIGNALS):
        logger.debug("Preference signal detected — routing to memory_writer")
        return "memory_writer"
    return END


def echo_stub(state: State) -> dict:
    return {"reply": f"[echo] {state.get('text') or '(empty)'}"}


def clear_pending_node(state: State) -> dict:
    """Auto-clear a timed-out parked flow (FR-5.2). Resets stage, drops the
    pending payload, and delivers a system message (the one reply allowed from a
    non-worker node, AD-2)."""
    return {
        "stage": "active",
        "pending": None,
        "reply": "I've cleared your earlier draft — feel free to start again.",
    }


def _wire_builder():
    """Define the graph topology once.

    Returns the configured (uncompiled) ``StateGraph`` builder. Both
    ``build_graph`` (dev/test) and ``build_graph_async`` (production) compile
    from this single source of nodes/edges so the topology is never defined
    twice. No BaseStore is wired: coach/memory_writer use the Supabase pgvector
    store directly via ``db/memory_store.py`` (AD-7, Story 3.3).
    """
    builder = StateGraph(State)

    # --- Nodes ---
    builder.add_node("load_state",        load_state_node)
    builder.add_node("trim_context",      trim_context_node)
    builder.add_node("clear_pending",     clear_pending_node)
    builder.add_node("normalize_input",   normalize_input_node)
    builder.add_node("triage",            triage_node)
    builder.add_node("echo_stub",         echo_stub)
    builder.add_node("reply_formatter",   reply_formatter_node)
    builder.add_node("classifier",        classifier_node)
    builder.add_node("nutrition_agent",   nutrition_agent_node)
    builder.add_node("training_agent",    training_agent_node)
    builder.add_node("meal_logger",       meal_logger_node)
    builder.add_node("weight_logger",     weight_logger_node)
    builder.add_node("workout_logger",    workout_logger_node)
    builder.add_node("plan_generator",    plan_generator_node)
    builder.add_node("coach",             coach_node)
    builder.add_node("memory_writer",     memory_writer_node)
    builder.add_node("red_flag",          red_flag_node)
    builder.add_node("out_of_scope",      out_of_scope_node)
    builder.add_node("onboarding",        onboarding_node)
    builder.add_node("payment_required",  payment_required_node)
    builder.add_node("checkin",           checkin_node)
    builder.add_node("weekly_summary",    weekly_summary_node)
    builder.add_node("re_engagement",     re_engagement_node)

    # --- Edges ---
    builder.add_edge(START,              "load_state")
    # trim_context sits between load_state and normalize_input so context is
    # bounded before any processing.
    builder.add_edge("load_state",       "trim_context")
    builder.add_edge("trim_context",     "normalize_input")
    builder.add_edge("normalize_input",  "triage")

    builder.add_conditional_edges(
        "triage",
        route_after_triage,
        {
            "echo_stub":        "echo_stub",
            "clear_pending":    "clear_pending",
            "classifier":       "classifier",
            "nutrition_agent":  "nutrition_agent",
            "meal_logger":      "meal_logger",
            "weight_logger":    "weight_logger",
            "workout_logger":   "workout_logger",
            "plan_generator":   "plan_generator",
            "onboarding":       "onboarding",
            "payment_required": "payment_required",
            "checkin":          "checkin",
            "weekly_summary":   "weekly_summary",
            "re_engagement":    "re_engagement",
        },
    )

    builder.add_conditional_edges(
        "classifier",
        route_after_classifier,
        {
            "nutrition_agent": "nutrition_agent",
            "training_agent":  "training_agent",
            "weight_logger":   "weight_logger",
            "coach":           "coach",
            "red_flag":        "red_flag",
            "out_of_scope":    "out_of_scope",
        },
    )

    builder.add_edge("echo_stub",        "reply_formatter")
    builder.add_edge("reply_formatter",  END)

    # meal/weight/workout loggers: route to memory_writer on preference signals,
    # otherwise end directly (one-off logs don't need memory extraction).
    builder.add_conditional_edges("nutrition_agent", _should_run_memory_writer)
    builder.add_conditional_edges("training_agent",  _should_run_memory_writer)
    builder.add_conditional_edges("meal_logger",    _should_run_memory_writer)
    builder.add_conditional_edges("weight_logger",  _should_run_memory_writer)
    builder.add_conditional_edges("workout_logger", _should_run_memory_writer)
    builder.add_conditional_edges("plan_generator", _should_run_memory_writer)

    # coach runs memory_writer only when the message signals a durable
    # preference — same gate as the loggers. This also avoids a Groq
    # tool_use_failed error on plain coaching turns with nothing to remember.
    builder.add_conditional_edges("coach", _should_run_memory_writer)
    builder.add_edge("memory_writer",    END)

    builder.add_edge("clear_pending",    END)
    builder.add_edge("red_flag",         END)
    builder.add_edge("out_of_scope",     END)
    builder.add_edge("onboarding",       END)
    builder.add_edge("payment_required", END)
    builder.add_edge("checkin",          END)
    builder.add_edge("weekly_summary",   END)
    builder.add_edge("re_engagement",    END)

    return builder


def build_graph():
    """Dev/test build path: compiles with a non-persistent ``MemorySaver``.

    Production must use ``build_graph_async`` with an injected
    ``AsyncPostgresSaver`` (wired in Stories 1.2/1.3). Kept for backward
    compatibility — the test suite and current callers import this and the
    module-level ``graph`` below.
    """
    from langgraph.checkpoint.memory import MemorySaver  # noqa: PLC0415

    builder = _wire_builder()
    checkpointer = MemorySaver()
    logger.warning(
        "Using MemorySaver — conversation state is NOT persistent across "
        "restarts. Production must use build_graph_async with an "
        "AsyncPostgresSaver (DATABASE_URL)."
    )
    return builder.compile(checkpointer=checkpointer)


async def build_graph_async(checkpointer):
    """Production async build path (AD-5).

    The caller owns the connection/pool and passes the (Async) checkpointer in.
    Runs the checkpointer's idempotent ``setup()`` when it exposes one (safe to
    call on every startup), then compiles the shared topology with it.
    """
    builder = _wire_builder()
    setup = getattr(checkpointer, "setup", None)
    if setup is not None:
        await setup()  # idempotent table creation (e.g. AsyncPostgresSaver)
    return builder.compile(checkpointer=checkpointer)


def ensure_production_persistence():
    """Refuse to start in production without a durable checkpointer (AD-6).

    Callers (Stories 1.2/1.3) invoke this before wiring the real
    ``AsyncPostgresSaver``. In any non-production environment it is a no-op so
    local/dev/CI keep the ``MemorySaver`` ergonomics.
    """
    if settings.ENV == "production" and not settings.DATABASE_URL:
        logger.error(
            "ENV=production but DATABASE_URL is unset — refusing to start "
            "without a persistent checkpointer (no silent MemorySaver fallback)."
        )
        raise SystemExit(1)


graph = build_graph()
