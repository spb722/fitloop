"""
utils/history.py — turn the State `messages` trail into LangChain messages.

The graph records each turn into state["messages"] as {"role", "content"} dicts
(user turns in normalize_input; assistant turns in the conversational workers).
Conversational nodes (coach, nutrition/training agents) feed a bounded window
of this trail into the LLM so follow-ups like "this workout" resolve.
"""
from __future__ import annotations

from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage

# How many recent turns to feed into a prompt. Bounded here (at read time)
# because state["messages"] uses an additive reducer and cannot be shrunk by a
# node return — so we never trim the stored list, only what we send the model.
HISTORY_WINDOW = 8


def recent_lc_history(
    messages: list[dict[str, Any]] | None,
    *,
    exclude_last: bool = False,
) -> list[BaseMessage]:
    """Return up to HISTORY_WINDOW recent turns as LangChain messages.

    exclude_last drops the final entry — used by nodes that append the current
    user turn separately (so it isn't duplicated).
    """
    msgs = list(messages or [])
    if exclude_last and msgs:
        msgs = msgs[:-1]
    msgs = msgs[-HISTORY_WINDOW:]
    out: list[BaseMessage] = []
    for m in msgs:
        content = (m or {}).get("content") or ""
        if not content:
            continue
        if m.get("role") == "assistant":
            out.append(AIMessage(content=content))
        else:
            out.append(HumanMessage(content=content))
    return out
