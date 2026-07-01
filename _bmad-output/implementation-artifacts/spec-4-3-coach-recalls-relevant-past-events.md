---
title: 'Story 4.3 — Coach Recalls Relevant Past Events'
type: 'feature'
created: '2026-07-01'
status: 'done'
baseline_commit: 'b36444c'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/spec-4-1-create-episodic-memory-table-and-store.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-3-3-migrate-coach-and-memory-writer-to-pgvector.md'
  - '{project-root}/_bmad-output/planning-artifacts/architecture/architecture-fitloop-2026-06-28/ARCHITECTURE-SPINE.md'
---

## Story

As a FitAgent user,
I want the coach to reference relevant things from my past when it helps,
so that advice feels continuous and personal rather than starting from scratch each time.

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Episodes are saved (Story 4.2) but the coach never reads them, so it can't say "given your shoulder issue last month…". The coach already retrieves preferences (Story 3.3); it needs the same for episodes.

**Approach:** In `workers/coach.py`, alongside the existing preference retrieval, also call `retrieve_relevant_episodes(_sb, chat_id, question, top_k=3)` and inject the results into the system prompt (a "Past events" block). Mirror the preference pattern exactly: only when there's a question, top_k-bounded (NFR-3), and wrapped in a `try/except` so a retrieval failure never breaks the reply. This closes Epic 4.

## Boundaries & Constraints

**Always:**
- Retrieve via `db.episodic_store.retrieve_relevant_episodes(_sb, chat_id, question, top_k=3)` — bounded (NFR-3 ≤200ms), chat_id-scoped through the RPC's mandatory `p_chat_id` (AD-4).
- Only retrieve when `question` is non-empty (skip otherwise — no wasted embed).
- Guard retrieval in its own `try/except` → log WARNING, fall back to no episodes; the reply must still be produced (hot-path resilience, same as preferences).
- Inject episodes into the system prompt as a distinct block; keep the existing profile + preferences blocks intact.
- `coach_node` keeps its current return contract (`reply`, `stage`, `messages`).

**Ask First:**
- Changing `top_k`, the retrieval budget, or the coach's return shape / prompt structure beyond adding the episodes block.

**Never:**
- Do not write episodes from `coach` (AD-9 — only `memory_writer` writes).
- Do not let episode retrieval raise into the reply path.
- Do not return another user's episodes (rely on the RPC `p_chat_id` filter, Story 4.1).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Behavior |
|----------|--------------|----------|
| Coaching turn | non-empty question | `retrieve_relevant_episodes(_sb, chat_id, question, top_k=3)`; episodes injected into system prompt |
| Relevant episode exists | e.g. prior "shoulder injury" episode | that summary appears in the coach's system context; reply can reference it |
| No episodes | user has none relevant | retrieval returns `[]`; coach replies normally, no error |
| Retrieval error | store/Ollama down | WARNING logged, episodes=[]; reply still produced |
| Isolation | any | RPC called with mandatory `p_chat_id == chat_id`; only that user's episodes eligible |
| Empty question | no text | skip episode retrieval |

## Acceptance Criteria

1. **Given** a coaching message, **when** `coach.py` builds its reply, **then** it calls `retrieve_relevant_episodes(...)` (top_k=3) for the current message and injects the results into the system prompt.
2. **Given** a user mentioned a shoulder injury earlier (saved as an episode), **when** they later ask a related coaching question, **then** the coach's context includes that episode (verifiable via the LangFuse trace) **and** the reply can reference it.
3. **Given** episode retrieval runs on the coach hot path, **when** it executes, **then** it is bounded to `top_k=3` and respects the ≤200ms budget (NFR-3).
4. **Given** a user with no relevant past episodes, **when** a coaching turn runs, **then** retrieval returns nothing and the coach replies normally without errors.
5. **Given** episode retrieval is scoped to the user, **when** it runs, **then** it uses the mandatory `p_chat_id` RPC parameter so only that user's episodes are eligible.

## Code Map

- `workers/coach.py` (UPDATE) — import `retrieve_relevant_episodes`; retrieve (guarded, top_k=3) in `coach_node`; add an `episodes` param to `_build_system` and render an episodes block; extend the `log_flow` line.
- `db/episodic_store.py` (READ — Story 4.1) — `retrieve_relevant_episodes(sb, chat_id, query, top_k=3)`.
- `tests/conftest.py` (UPDATE) — extend the autouse `_stub_memory_sb` fixture to also stub `workers.coach.retrieve_relevant_episodes` → `[]` (so coach/graph tests don't hit real `embed`).
- `tests/test_coach.py` (UPDATE) — add episode-injection/resilience/scope tests.

## Tasks & Acceptance

**Execution:**

- [x] **`workers/coach.py` — retrieve + inject episodes.** Add `from db.episodic_store import retrieve_relevant_episodes`. In `coach_node`, after the memories retrieval, add `episodes: list[dict] = []; if question: try: episodes = retrieve_relevant_episodes(_sb, state["chat_id"], question, top_k=3) except Exception as exc: logger.warning("episode retrieval failed: %s", exc)`. Extend `_build_system(profile, memories=None, episodes=None)` to render a `## Past events` block from `[{summary, key_topics, similarity}]` (lines of `- {summary}`). Pass `episodes` into `_build_system`. Extend the `log_flow` COACH line with `episodes={len(episodes)}`. (AC #1, #2, #3, #4, #5.)
- [x] **`tests/conftest.py` — stub episode retrieval by default.** In the autouse `_stub_memory_sb` fixture, add `patch("workers.coach.retrieve_relevant_episodes", return_value=[])` so existing coach/graph tests don't call the real (embedding) function. Tests that assert on episodes override it explicitly.
- [x] **`tests/test_coach.py` — episode tests.** Patch `workers.coach.retrieve_relevant_episodes`: (a) coaching turn → called once with `chat_id` and `top_k=3`; a returned episode's summary appears in the system message (AC #1, #2, #5). (b) `[]` → coach still replies normally (AC #4). (c) retrieval raises → coach still replies (hot-path guard). Keep existing memory tests passing (they now also rely on the autouse episode stub).

**Acceptance mapping:** AC #1 → (a); AC #2 → (a) summary-in-prompt (live LangFuse trace is manual); AC #3 → `top_k=3` asserted (≤200ms is live/manual); AC #4 → (b); AC #5 → (a) `p_chat_id`/chat_id arg + RPC filter from Story 4.1.

## Design Notes

```python
# workers/coach.py
from db.episodic_store import retrieve_relevant_episodes

def _build_system(profile, memories=None, episodes=None) -> str:
    ...  # profile_block, memory_block unchanged
    episode_block = ""
    if episodes:
        lines = [f"- {e.get('summary', '')}" for e in episodes if e.get("summary")]
        if lines:
            episode_block = "\n\n## Past events\n" + "\n".join(lines)
    return f"{_SOUL}\n\n{_GUARDRAILS}\n\n{_COACH}{profile_block}{memory_block}{episode_block}"

def coach_node(state):
    question = state.get("text") or ""
    profile  = state.get("profile")
    memories: list[dict] = []
    episodes: list[dict] = []
    if question:
        try:
            memories = retrieve_relevant_memories(_sb, state["chat_id"], question, top_k=5)
        except Exception as exc:
            logger.warning("memory retrieval failed: %s", exc)
        try:
            episodes = retrieve_relevant_episodes(_sb, state["chat_id"], question, top_k=3)
        except Exception as exc:
            logger.warning("episode retrieval failed: %s", exc)
    ...
    SystemMessage(content=_build_system(profile, memories, episodes))
```

Notes:
- Separate `try/except` per retrieval so a failure in one doesn't suppress the other; both fall back to `[]` and never break the reply (mirrors the preference guard from Story 3.3).
- Episodes use `top_k=3` (preferences use 5) — episodes are longer summaries; keeps the prompt lean and within the hot-path budget.
- `_build_system`'s new `episodes` param is keyword/optional, so nothing else calling it breaks.
- The autouse conftest stub is required because coach tests patch `retrieve_relevant_memories` per-test but not episodes; without a default stub, real `embed()` (Ollama) would run for coach-reaching tests. Explicit patches in the new tests override the stub.

## Verification

**Commands (deterministic):**
- `python3 -m pytest tests/ -q` — all pass incl. new episode tests.
- `python3 -c "import workers.coach"` — imports cleanly.
- `grep -n "retrieve_relevant_episodes" workers/coach.py` — retrieval wired.

**Manual / integration (live Supabase + Ollama + LangFuse):**
- Save a "shoulder injury" episode (via a coaching turn), then ask a related question later; confirm the LangFuse trace shows the episode in the coach's system prompt and the reply can reference it, within the 200ms retrieval budget.

## Dev Agent Record

### Agent Model Used

claude-opus-4-8[1m]

### Debug Log References

- Added an autouse conftest stub for `workers.coach.retrieve_relevant_episodes` → `[]`; without it, coach-reaching tests (which patch memories but not episodes) would call the real function → real `embed()`/Ollama. New episode tests override the stub explicitly.

### Completion Notes List

- `coach_node` now retrieves episodes (`retrieve_relevant_episodes(_sb, chat_id, question, top_k=3)`) alongside preferences, each in its own `try/except` → WARNING + `[]` on failure (hot-path resilient; AC #3, #4). Only runs when `question` is non-empty.
- `_build_system` gains an optional `episodes` param and renders a `## Relevant past events` block (`- {summary}` lines), keeping profile + preferences blocks intact (AC #1, #2).
- chat_id isolation (AC #5): retrieval passes `chat_id`; the RPC's mandatory `p_chat_id` filter (Story 4.1) enforces it.
- AD-9 upheld: coach only *reads* episodes — no `save_episode` in `coach.py` (grep-verified). Return contract unchanged.
- `log_flow` COACH line now includes `episodes={len(episodes)}`.

### Verification

- `python3 -m pytest tests/ -q` → **255 passed** (252 prior + 3 new), 0 regressions.
- `python3 -m pytest tests/test_coach.py -q` → **9 passed**.
- `grep -c save_episode workers/coach.py` → 0 (AD-9); `grep -c retrieve_relevant_episodes workers/coach.py` → 2 (import + call).
- `ruff check workers/coach.py tests/test_coach.py tests/conftest.py` → All checks passed.

### File List

- `workers/coach.py` (modified) -- import + guarded `retrieve_relevant_episodes` (top_k=3); `episodes` block in `_build_system`; log line updated.
- `tests/conftest.py` (modified) -- autouse stub for `retrieve_relevant_episodes` → `[]`.
- `tests/test_coach.py` (modified) -- 3 episode tests (inject+scope+top_k, no-episodes, retrieval-error resilience).

## Change Log

- 2026-07-01 -- Story 4.3 implemented (closes Epic 4): coach retrieves top-3 relevant episodes (guarded, chat_id-scoped) and injects them into the system prompt; read-only (AD-9). 3 tests added + autouse episode stub, full suite green (255 passed).

## Status

done
