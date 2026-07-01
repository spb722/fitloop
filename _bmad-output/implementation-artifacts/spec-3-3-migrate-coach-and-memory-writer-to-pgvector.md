---
title: 'Story 3.3 — Migrate Coach & Memory Writer to pgvector'
type: 'feature'
created: '2026-07-01'
status: 'done'
baseline_commit: '3ceaf41'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/spec-3-2-build-semantic-memory-store-module.md'
  - '{project-root}/_bmad-output/planning-artifacts/architecture/architecture-fitloop-2026-06-28/ARCHITECTURE-SPINE.md'
---

## Story

As a FitAgent user,
I want my stated preferences to survive restarts and reach the coach only when relevant,
so that coaching replies stay personalized without dumping my whole preference history into every prompt.

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** `coach_node` and `memory_writer_node` still use the ephemeral `InMemoryStore` (`store.search`/`store.put`), so learned preferences are lost on restart and the coach dumps *all* memories into every prompt. Story 3.2 built the durable pgvector store; nothing uses it on the live path yet.

**Approach (AD-7):** Remove the `store: BaseStore` parameter from both nodes and the `InMemoryStore` from `graph.py`. `memory_writer` calls `save_memory(...)` (and reads existing values via a new `list_memories(...)` for the prompt's merge context). `coach` calls `retrieve_relevant_memories(...)` and injects only the top-k results. Both reach Supabase via `db/memory_store.py` using a module-level `_sb = get_client()` — the same pattern as the loggers. This is a topology + two-worker change; keep everything else (routing, `_should_run_memory_writer`, reply contract) intact.

## Boundaries & Constraints

**Always:**
- AD-7: remove `store` from `coach_node`/`memory_writer_node` signatures and from `graph.py`'s `compile(...)`; `store` is no longer passed to any node. Remove the `InMemoryStore` import.
- `memory_writer` is the only writer; `coach` is the only retriever (AD-9). Both go through `db/memory_store.py` (no direct `sb.table(...)` in the workers).
- Preserve the merge behavior: `memory_writer` feeds existing memories to the LLM (prompt requires it — "produce a MERGED value"). Add `list_memories(sb, chat_id)` to `memory_store.py` for this read.
- `coach` retrieval is hot-path: `top_k=5`, bounded (NFR-3 ≤200ms). Guard retrieval in a `try/except` → log WARNING, fall back to no memories, so a store/Ollama outage never breaks the reply.
- `memory_writer` returns `{}` and never sets `reply` (AD-2); keeps its existing swallow-on-LLM-no-op behavior.
- `mem_type` uses the existing `MemoryItem` vocabulary; the retrieved shape is `{mem_type, value, similarity}` (update `coach`'s prompt-building to the new keys).
- Match the logger convention: module-level `_sb = get_client()` in both workers (conftest patches it per-fixture).

**Ask First:**
- Any change to routing/topology beyond removing `store`, or to `db/memory_store.py`'s existing function contracts (3.2).

**Never:**
- Do not keep `InMemoryStore` alongside pgvector (AD-7 — two backends cause silent stale reads).
- Do not embed anywhere but `save_memory`/`retrieve_relevant_memories` (AD-9).
- Do not let coach retrieval raise into the reply path.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Save preference | memory_writer runs post-coach | `save_memory(_sb, chat_id, item.type, item.value)` per extracted item; existing values fed to LLM via `list_memories` | LLM no-op swallowed (existing) |
| Coach retrieval | coaching turn, non-empty text | `retrieve_relevant_memories(_sb, chat_id, text, top_k=5)`; only top-k injected into system prompt | retrieval error → WARNING, memories=[] (reply still sent) |
| Coach, empty text | no question text | skip retrieval (memories=[]) | — |
| Graph compile | `build_graph()` / `build_graph_async()` | compiles with **no** `store`; nodes receive no `store` (AD-7) | — |
| Persistence across restart | user said "I hate running", process restarts | after restart, coach retrieval surfaces the pref (pgvector) | — (live-DB manual) |
| Isolation | many users' prefs | retrieval returns only this `chat_id`'s rows (RPC `p_chat_id`, Story 3.2) | — |

</frozen-after-approval>

## Acceptance Criteria

1. **Given** `workers/memory_writer.py`, **when** it saves a preference, **then** it calls `save_memory(...)` instead of `store.put(...)`, **and** the `store: BaseStore` parameter is removed from `memory_writer_node`.
2. **Given** `workers/coach.py`, **when** it builds a reply, **then** it calls `retrieve_relevant_memories(...)` and injects only the top-k results into the prompt, **and** the `store: BaseStore` parameter is removed from `coach_node`.
3. **Given** `graph.py`, **when** the graph is compiled, **then** `InMemoryStore` is removed from `compile(store=...)` and `store` is no longer passed to any node (AD-7).
4. **Given** a user states "I hate running" and the process later restarts, **when** they ask a related coaching question, **then** the coach reply reflects that preference (persisted to pgvector). *(Live-DB manual.)*
5. **Given** a user with many saved preferences, **when** a coaching turn runs, **then** only the top-k most relevant appear in the coach prompt (verifiable in LangFuse) **and** retrieval stays within ≤200ms (NFR-3). *(Live-DB manual; top_k=5 enforced in code.)*

## Code Map

- `db/memory_store.py` (UPDATE) — add `list_memories(sb, chat_id) -> list[dict]` (plain select, chat_id-scoped) for the memory_writer merge context.
- `workers/coach.py` (UPDATE) — drop `store`/`BaseStore`/`_load_memories`; add `_sb = get_client()` + `retrieve_relevant_memories`; update `_build_system` memory block to `{mem_type, value}`.
- `workers/memory_writer.py` (UPDATE) — drop `store`/`BaseStore`; add `_sb` + `save_memory`/`list_memories`; `_existing_summary` reads via `list_memories`.
- `graph.py` (UPDATE) — remove `InMemoryStore` import; `_wire_builder` returns builder only; `build_graph`/`build_graph_async` compile without `store=`.
- `tests/conftest.py` (UPDATE) — add `workers.coach._sb` and `workers.memory_writer._sb` to the fixture patch lists so graph-level tests reaching these nodes use the mock (select/rpc chains returning `data=[]`).
- `tests/test_coach.py` (UPDATE) — remove `InMemoryStore`/`store=`; patch `workers.coach.retrieve_relevant_memories`.
- `tests/test_memory_writer.py` (UPDATE) — remove `InMemoryStore`; patch `workers.memory_writer.save_memory`/`list_memories`; fix `test_graph_compiles_with_store` (no store now) and the coach-sees-memory integration test (patch retrieval).

## Tasks & Acceptance

**Execution:**

- [x] **`db/memory_store.py` — add `list_memories`.** `list_memories(sb, chat_id) -> list[dict]`: `res = sb.table("user_memories").select("mem_type, value").eq("chat_id", chat_id).execute()`; return `[{"mem_type": r["mem_type"], "value": r["value"]} for r in (res.data or [])]`. (Supports AC #1 merge context.)
- [x] **`workers/memory_writer.py` — migrate to pgvector.** Remove `from langgraph.store.base import BaseStore`; add `from db.client import get_client`, `from db.memory_store import list_memories, save_memory`, `_sb = get_client()`. `_existing_summary(chat_id)` → build from `list_memories(_sb, chat_id)` (`- {mem_type}: {value}`). `memory_writer_node(state)` (drop `*, store`): on each `decision.items`, `save_memory(_sb, chat_id, item.type, item.value)`. Keep the try/except no-op swallow and `return {}`. (AC #1.)
- [x] **`workers/coach.py` — migrate to pgvector.** Remove `BaseStore`/`_load_memories`; add `from db.client import get_client`, `from db.memory_store import retrieve_relevant_memories`, `_sb = get_client()`. `coach_node(state)` (drop `*, store`): `question = state.get("text") or ""`; `memories = []`; if question, `try: memories = retrieve_relevant_memories(_sb, state["chat_id"], question, top_k=5) except Exception: logger.warning(...)`. Update `_build_system` memory block to read `m.get("mem_type")`/`m.get("value")`. (AC #2, #5.)
- [x] **`graph.py` — remove InMemoryStore (AD-7).** Remove `from langgraph.store.memory import InMemoryStore`. `_wire_builder()` returns `builder` only (drop `store`). `build_graph()` and `build_graph_async()` call `builder = _wire_builder()` and `builder.compile(checkpointer=...)` with **no** `store=`. (AC #3.)
- [x] **`tests/conftest.py` — patch worker `_sb`.** In fixtures that build/invoke the graph (`mock_active_user`, and any others exercising coach/memory_writer), add `patch("workers.coach._sb", mock)` and `patch("workers.memory_writer._sb", mock)`; ensure the shared mock's `table().select().eq().execute()` and `rpc().execute()` return `data=[]` so `list_memories`/`retrieve` don't iterate a bare MagicMock.
- [x] **`tests/test_coach.py` — rewrite for pgvector.** Drop `InMemoryStore` and `store=` args. Patch `workers.coach.retrieve_relevant_memories`: (a) returns `[]` → coach still replies; (b) returns `[{"mem_type":"training_pref","value":"hates running","similarity":0.9}]` → assert the system message contains "hates running". Keep the reply/stage assertions.
- [x] **`tests/test_memory_writer.py` — rewrite for pgvector.** Drop `InMemoryStore`. Patch `workers.memory_writer.save_memory` (assert called with `(_sb-or-any, chat_id, item.type, item.value)`) and `list_memories` (return `[]`). Update the per-type tests to assert `save_memory` calls instead of `store.search`. Fix `test_graph_compiles_with_store` → `test_graph_compiles` (assert `build_graph()` compiles; no store). Fix `test_coach_influences_memory_then_coach_sees_it` → patch `workers.coach.retrieve_relevant_memories` to return the seeded pref and assert it reaches the coach prompt.

**Acceptance Criteria (verification mapping):**
- AC #1 → memory_writer save_memory tests. AC #2 → coach retrieval injection tests. AC #3 → graph compiles with no store (unit) + `grep` no `InMemoryStore`. AC #4/#5 → live-DB manual (persistence across restart, top-k in LangFuse, 200ms); `top_k=5` enforced and asserted in code/tests.

## Design Notes

```python
# workers/coach.py (excerpt)
from db.client import get_client
from db.memory_store import retrieve_relevant_memories
_sb = get_client()

def coach_node(state: State) -> dict:
    question = state.get("text") or ""
    profile  = state.get("profile")
    memories: list[dict] = []
    if question:
        try:
            memories = retrieve_relevant_memories(_sb, state["chat_id"], question, top_k=5)
        except Exception as exc:  # hot path: never break the reply
            logger.warning("memory retrieval failed: %s", exc)
    ...
# _build_system memory block:
#   f"- {m.get('mem_type', '?')}: {m.get('value', '')}"
```

```python
# workers/memory_writer.py (excerpt)
from db.client import get_client
from db.memory_store import list_memories, save_memory
_sb = get_client()

def _existing_summary(chat_id: str) -> str:
    rows = list_memories(_sb, chat_id)
    if not rows:
        return ""
    lines = [f"- {r['mem_type']}: {r['value']}" for r in rows if r.get("value")]
    return "\n\nExisting memories for this user:\n" + "\n".join(lines)

def memory_writer_node(state: State) -> dict:
    ...
    for item in decision.items:
        save_memory(_sb, chat_id, item.type, item.value)
    return {}
```

```python
# graph.py
def _wire_builder():
    builder = StateGraph(State)
    ...  # nodes + edges (no InMemoryStore)
    return builder

def build_graph():
    from langgraph.checkpoint.memory import MemorySaver
    builder = _wire_builder()
    logger.warning("Using MemorySaver — ...")
    return builder.compile(checkpointer=MemorySaver())

async def build_graph_async(checkpointer):
    builder = _wire_builder()
    setup = getattr(checkpointer, "setup", None)
    if setup is not None:
        await setup()
    return builder.compile(checkpointer=checkpointer)
```

Notes:
- Module-level `_sb = get_client()` matches the loggers; conftest patches `workers.coach._sb`/`workers.memory_writer._sb` per fixture (client is captured at import, so patch the attribute, not `db.client._client`).
- The retrieved memory shape changed (`mem_type` not `type`) — `_build_system` must use the new key or the memory block silently renders blanks.
- `list_memories` is a plain (non-embedded) select — cheap; used only by memory_writer (post-reply, AD-9), not the hot path.
- Removing `store` from the compiled graph means `g.store is None`; the old `test_graph_compiles_with_store` assertion must change.

## Verification

**Commands (deterministic, no DB/network):**
- `python3 -m pytest tests/ -q` — all pass (rewritten coach/memory_writer tests + unchanged rest).
- `python3 -c "import graph, workers.coach, workers.memory_writer"` — import cleanly.
- `grep -n "InMemoryStore\|BaseStore\|store\.put\|store\.search" graph.py workers/coach.py workers/memory_writer.py` — no matches (store fully removed).

**Manual / integration (live Supabase + Ollama — AC #4, #5):**
- With the migration applied and Ollama serving `nomic-embed-text`: state "I hate running", restart the process, ask a cardio question → the reply reflects the aversion. Confirm in a LangFuse trace that only top-k prefs are in the coach prompt and retrieval is within the 200ms budget.

## Dev Agent Record

### Agent Model Used

claude-opus-4-8[1m]

### Debug Log References

- Two existing tests still called the old `coach_node(..., store=)`: `test_history_context.py::test_coach_sees_prior_workout_turn` (fixed — dropped the store; the autouse `_stub_memory_sb` makes retrieval return []). The `test_coach.py`/`test_memory_writer.py` rewrites were expected.
- Pre-existing E402 in `memory_writer.py` (module `logger` sat above the import block) surfaced when linting the rewritten file — fixed by moving `logger` below the imports (idiomatic order), since I was already reworking that import block.
- Added an autouse conftest fixture `_stub_memory_sb` patching `workers.coach._sb`/`workers.memory_writer._sb` with a mock whose select/rpc/upsert/delete chains return `data=[]`, so any graph-level test reaching these nodes stays hermetic without per-fixture edits.

### Completion Notes List

- **AD-7 complete:** `InMemoryStore` removed from `graph.py`; `_wire_builder()` returns the builder only; both compile paths drop `store=`. `graph.graph.store is None` verified.
- `coach_node(state)` (no store): retrieves top-5 relevant memories via `retrieve_relevant_memories(_sb, ...)` and injects only those (`{mem_type, value}`) into the system prompt. Retrieval is wrapped in try/except → WARNING + `[]`, so a store/Ollama outage never breaks the reply (hot-path resilience). Skips retrieval when text is empty.
- `memory_writer_node(state)` (no store): saves via `save_memory(_sb, chat_id, item.type, item.value)` (atomic upsert from 3.2) and feeds existing values to the LLM via the new `list_memories(_sb, chat_id)` for merge context (the prompt requires it). Still returns `{}` and swallows the LLM no-op.
- `db/memory_store.py`: added `list_memories` (plain chat_id-scoped select; off the hot path).
- Both workers use module-level `_sb = get_client()` (logger convention). No routing/topology change beyond store removal; `_should_run_memory_writer` and the reply contract intact.
- AC #4/#5 (persistence-across-restart, top-k-in-LangFuse, ≤200ms) require live Supabase + Ollama — manual. `top_k=5` is enforced in code and asserted in tests.

### Verification

- `python3 -m pytest tests/ -q` → **221 passed** (219 prior + net new; test_coach & test_memory_writer rewritten, +list_memories tests), 0 regressions.
- `python3 -c "import graph; graph.graph.store"` → `None` (AD-7).
- `grep -n "InMemoryStore|BaseStore|store\.put|store\.search|store=" graph.py workers/coach.py workers/memory_writer.py` → only a descriptive comment; no store code remains.
- `ruff check` on all touched files → All checks passed.

### File List

- `db/memory_store.py` (modified) -- added `list_memories(sb, chat_id)`.
- `workers/coach.py` (modified) -- dropped `store`/`BaseStore`/`_load_memories`; `_sb` + `retrieve_relevant_memories` (top_k=5, guarded); `_build_system` reads `mem_type`.
- `workers/memory_writer.py` (modified) -- dropped `store`/`BaseStore`; `_sb` + `save_memory`/`list_memories`; moved `logger` below imports.
- `graph.py` (modified) -- removed `InMemoryStore`; `_wire_builder` returns builder only; compile paths drop `store=`.
- `tests/conftest.py` (modified) -- autouse `_stub_memory_sb` patching coach/memory_writer `_sb`.
- `tests/test_coach.py` (modified) -- rewritten for pgvector retrieval (patch `retrieve_relevant_memories`); added retrieval-error resilience test.
- `tests/test_memory_writer.py` (modified) -- rewritten for `save_memory`/`list_memories`; graph tests assert no store.
- `tests/test_memory_store.py` (modified) -- added `list_memories` tests.
- `tests/test_history_context.py` (modified) -- dropped the stale `store=` arg.

## Change Log

- 2026-07-01 -- Story 3.3 implemented (AD-7): migrated coach (retrieve top-k) and memory_writer (save_memory) to the pgvector store; removed InMemoryStore from graph.py; added `list_memories` for merge context. Coach retrieval guarded on the hot path. Tests rewritten across coach/memory_writer/history/store + autouse `_sb` stub. Full suite green (221 passed).

## Status

done
