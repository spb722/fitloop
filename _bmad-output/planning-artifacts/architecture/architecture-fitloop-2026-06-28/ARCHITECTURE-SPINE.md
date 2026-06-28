---
name: 'FitAgent — Agent Harness Upgrade'
type: architecture-spine
purpose: build-substrate
altitude: feature
paradigm: 'pipeline with triage gate (pipes-and-filters variant)'
scope: 'All 5 upgrade phases — persistent checkpointing, Whisper, LangFuse, semantic memory, loop guardrails, episodic memory, eval'
status: final
created: '2026-06-28'
updated: '2026-06-28'
binds: ['FR-1 through FR-8', 'NFR-1 through NFR-7']
sources: ['prd-fitloop-2026-06-28/prd.md', 'fitagent-harness-upgrade.html', 'docs/handoff/fitagent-langgraph-handoff.md']
companions: ['prd-fitloop-2026-06-28/prd.md']
---

# Architecture Spine — FitAgent Agent Harness Upgrade

## Design Paradigm

**Pipeline with triage gate** — a pipes-and-filters graph where every user turn flows through a fixed entry pipeline and exactly one worker handles it per turn. The triage gate selects the worker without consulting an LLM when state already determines the destination. The LLM classifier fires only for active users with ambiguous intent.

```
entry pipeline → triage gate → exactly one worker → optional memory_writer → END
```

This topology is fixed. Phases 1–5 add depth to nodes and new persistent layers; they do not change the routing shape.

---

## Invariants & Rules

### AD-1 — Single flat StateGraph, no supervisor [ADOPTED]

- **Binds:** all phases, all workers, graph.py
- **Prevents:** introduction of a hierarchical agent team, sub-graphs with their own routing, or a supervisor node that calls other agents
- **Rule:** One compiled `StateGraph`; one entry pipeline; one triage gate; one worker per turn. Workers may not invoke the graph or other workers.

---

### AD-2 — State mutation protocol [ADOPTED]

- **Binds:** all nodes, all phases
- **Prevents:** full-state replacement, node-level message list truncation, multiple workers setting `reply`
- **Rule:** Every node returns only the keys it changes. `messages` uses `operator.add` (append-only reducer) — it cannot be truncated from a node return. Context is bounded at *read time* in `utils/history.py`, not by trimming the stored list. Exactly one node per turn sets `reply`: the routed worker. No other node — including `memory_writer`, entry nodes, or `clear_pending` — may set `reply` except to deliver a system message (e.g. pending timeout). `memory_writer` always returns `{}`.

---

### AD-3 — LLM decides, code executes [ADOPTED]

- **Binds:** all workers, all phases
- **Prevents:** LLM writing to Supabase, LLM performing arithmetic totals, LLM returning free-form decisions when a typed schema exists
- **Rule:** Every LLM call uses `.with_structured_output(PydanticSchema)`. The node code executes the decision: DB writes, arithmetic, reply formatting. No prompt may instruct the model to write data or compute totals.

---

### AD-4 — `chat_id` isolation, extended to new tables [ADOPTED + EXTENDED]

- **Binds:** all DB access, all pgvector RPCs (Phases 3–4), all new Supabase functions, all ingress boundaries
- **Prevents:** cross-user data leakage in the memory and episodic stores; silent conversation-history splits caused by `chat_id` type mismatches in the checkpointer
- **Rule:** Every Supabase query is scoped by `.eq("chat_id", chat_id)`. Every pgvector RPC (`match_user_memories`, `match_episodic_memory`) must accept `p_chat_id` as a mandatory parameter and filter on it. No RPC may return rows for a `chat_id` other than the one supplied. Add an isolation test per new table.

  `chat_id` must be cast to `str` at **every** ingress boundary: `telegram_in.py` (receives `int` from python-telegram-bot — cast before `ainvoke`) and `cron/scheduler.py` (reads `int` from Supabase `clients` table — cast to `str(user["chat_id"])` before passing as `thread_id`). An `int`/`str` mismatch silently creates a different `thread_id` in the checkpointer, splitting conversation history across invocation contexts.

---

### AD-5 — Async graph invocation only (Phase 1+)

- **Binds:** `channel/telegram_in.py`, `cron/scheduler.py`, `graph.py`
- **Prevents:** mixing sync `graph.invoke()` and async `graph.ainvoke()` after Phase 1, breaking the `AsyncPostgresSaver` async interface
- **Rule:** After Phase 1, the graph is always invoked via `ainvoke()`. `telegram_in.py` already does this. `cron/scheduler.py` must switch `invoke_cron_for_user` to `asyncio.run(graph.ainvoke(...))`. The sync `graph.invoke()` call must not exist in any code path that uses `AsyncPostgresSaver`.

---

### AD-6 — Checkpointer lifecycle: two contexts (Phase 1)

- **Binds:** `graph.py`, `channel/telegram_in.py`, `cron/scheduler.py`
- **Prevents:** using `async with AsyncPostgresSaver.from_conn_string()` as a per-request context manager in a long-running process (closes the connection after each turn), and using a module-level `graph = build_graph()` that cannot hold an async checkpointer
- **Rule:** Two lifecycle patterns, one per execution context:

  **Bot (long-running process):** `AsyncPostgresSaver` is built once from a `psycopg_pool.AsyncConnectionPool`, held for the process lifetime. `graph.py` exports `async def build_graph_async(checkpointer)` for this path. `build_app()` in `telegram_in.py` calls this once at startup. `AsyncConnectionPool` must be constructed with `kwargs={"autocommit": True}` (Psycopg 3 requirement for LangGraph checkpointer).

  **Cron (short-lived subprocess):** `async with AsyncPostgresSaver.from_conn_string(DATABASE_URL)` per run is acceptable — the process exits after the run.

  **Tests / dev without `DATABASE_URL`:** module-level `build_graph()` continues to compile with `MemorySaver`. Tests import `build_graph()`, not `build_graph_async()`.

  **Production startup assertion:** In any production execution context (bot or cron — detected via `settings.ENV == "production"` or equivalent), if `DATABASE_URL` is absent at startup the process must log the error and exit rather than silently falling back to `MemorySaver`. Silent fallback in production means state is lost on restart without warning.

```mermaid
flowchart LR
    subgraph Bot["Bot Process (long-running)"]
        P[AsyncConnectionPool] -->|once at startup| CK[AsyncPostgresSaver]
        CK --> G[compiled graph]
        G -->|ainvoke per message| G
    end
    subgraph Cron["Cron Subprocess (short-lived)"]
        AW["async with from_conn_string()"] -->|per run| CK2[AsyncPostgresSaver]
        CK2 --> G2[compiled graph]
        G2 -->|ainvoke once| END
    end
    subgraph Tests
        MS[MemorySaver] --> G3[build_graph]
    end
```

---

### AD-7 — Memory store migration: remove `BaseStore` injection (Phase 3)

- **Binds:** `workers/coach.py`, `workers/memory_writer.py`, `graph.py`
- **Prevents:** two competing memory backends (InMemoryStore and pgvector) coexisting after Phase 3, causing silent reads from stale in-memory state
- **Rule:** Phase 3 removes the `store: BaseStore` parameter from `coach_node` and `memory_writer_node`. Both call Supabase via `db/memory_store.py` directly — consistent with the logger pattern (`meal_logger`, etc.). `graph.py` removes `InMemoryStore` from the `compile(store=store)` call. The `store` argument is no longer passed to any node.

---

### AD-8 — Shared embedding space: one model, one dimension (Phases 3–4)

- **Binds:** `db/user_memories.sql`, `db/episodic_memory.sql`, `db/memory_store.py`, `db/episodic_store.py`, `settings.py`
- **Prevents:** `user_memories` and `episodic_memory` using different vector dimensions (making cross-table queries or future merges impossible), and silent quality degradation when the embedding model changes
- **Rule:** Both tables declare `VECTOR(N)` where `N = settings.EMBED_DIM`. Both use the same embedding model (`settings.EMBED_MODEL`). Both migrations must be authored in the same deployment. Changing the embedding model after first write requires a full re-embed of both tables via a migration script.

  `EMBED_DIM` must be a resolved constant — not TBD or an open question — before Phase 3 migration is authored and committed. Phase 4 inherits Phase 3's `EMBED_DIM` from `settings.py` without re-opening. Once the Phase 3 migration is committed, `EMBED_DIM` is frozen; changing it requires a data migration, not a setting change.

---

### AD-9 — Memory write is always post-reply (Phases 3–4)

- **Binds:** `graph.py` (conditional edges), `workers/memory_writer.py`, `db/memory_store.py`, `db/episodic_store.py`
- **Prevents:** embedding writes blocking the hot path and adding latency to the user reply; workers calling `save_memory()` or `save_episode()` directly
- **Rule:** `memory_writer` is the only node that writes to `user_memories` or `episodic_memory`. It runs only as the final node in a turn (after `reply` is set). No worker may import or call `db/memory_store.py` or `db/episodic_store.py` directly. Retrieval embeddings (in `coach_node`) are on the hot path and must always be `top_k`-bounded (default 5 for preferences, 3 for episodes).

```mermaid
flowchart LR
    W[worker sets reply] --> GW{pref signal or coaching intent?}
    GW -->|yes| MW[memory_writer\nsave_memory + save_episode]
    GW -->|no| END
    MW --> END
```

---

### AD-10 — LangFuse as strict no-op side-car (Phase 2+)

- **Binds:** `utils/tracing.py`, `channel/telegram_in.py`, `cron/scheduler.py`, all future LangFuse calls
- **Prevents:** tracing errors surfacing to users, tracing adding synchronous latency
- **Rule:** `make_langfuse_handler()` returns `None` when `LANGFUSE_PUBLIC_KEY` is absent; the `callbacks` list in the graph config is empty. No tracing code may raise in the reply path. LangFuse scores (Phase 5) are fire-and-forget; never awaited inline.

---

### AD-11 — Eval out-of-band; judge model asymmetry (Phase 5)

- **Binds:** `utils/eval.py`, `settings.py`
- **Prevents:** eval latency reaching users, self-preference bias in quality scores, judge/coach model drift invalidating comparisons
- **Rule:** All `eval_*` functions in `utils/eval.py` are async and fire-and-forget — never awaited in `_handle_message` or `invoke_cron_for_user`. `MODEL_STRONG` must be set to a model stronger than `MODEL_FAST` before Phase 5 is deployed. The judge prompt (`prompts/eval_judge.md`) and the judge model are frozen for the duration of a baseline→post-tuning comparison; the prompt file's hash is embedded in each LangFuse score.

---

### AD-12 — Prompts in `prompts/*.md` only [ADOPTED]

- **Binds:** all workers, all agents, new Phase 5 prompts
- **Prevents:** inline prompt strings in Python drifting from their reviewed versions
- **Rule:** Every LLM system prompt lives in `prompts/*.md` and is loaded at module init via `Path(...).read_text()`. No prompt content in Python source. New prompts required: `prompts/eval_judge.md` (Phase 5); `prompts/episode_summarizer.md` (Phase 4, if the heuristic is upgraded to an LLM call).

---

## Dependency Direction

Workers and entry nodes point inward toward `db/`, `utils/`, `schemas`, `settings`, `prompts`. Nothing in `db/` or `utils/` may import from `workers/`, `agents/`, `channel/`, or `graph.py`. `graph.py` is the only file that may import from `workers/` and `agents/` simultaneously.

```mermaid
graph TD
    CH[channel/] --> G[graph.py]
    CR[cron/] --> G
    G --> EN[entry/]
    G --> WK[workers/]
    G --> AG[agents/]
    EN --> DB[db/]
    EN --> UT[utils/]
    EN --> SC[schemas.py]
    WK --> DB
    WK --> UT
    WK --> SC
    WK --> PR[prompts/]
    AG --> DB
    AG --> UT
    AG --> SC
    AG --> PR
    DB --> ST[settings.py]
    UT --> ST
```

---

## Consistency Conventions

| Concern | Convention |
|---|---|
| Node naming | `{name}_node` for all LangGraph node functions; `route_after_{name}` for conditional edge functions |
| Worker structure | `workers/<name>.py` + `prompts/<name>.md` + Pydantic schema in `schemas.py` |
| DB access | Lazy singleton via `db/client.py:get_client()`; cached as module-level `_sb = get_client()` in each worker |
| New pgvector helpers | `db/memory_store.py` (semantic), `db/episodic_store.py` (episodic); no other module may write to these tables |
| LLM client | `ChatOpenAI(model=..., base_url=GROQ_BASE_URL, api_key=GROQ_API_KEY)`; `.with_structured_output(Schema)` for decision nodes |
| Error handling | Workers catch LLM exceptions and return a safe `reply`; never raise out of a node. Entry nodes (including `normalize_input` Whisper transcription) swallow exceptions, log at WARNING, and fall back to a safe empty/default value — e.g. transcription failure sets `text = ""`. `memory_writer` logs and swallows exceptions (known Groq `tool_use_failed` no-op). |
| Secrets | All secrets via `settings.py` from env vars; never hardcoded; new keys go in `.env.example` |
| `chat_id` type | Always `str`; cast at **every** ingress boundary: `telegram_in.py` and `cron/scheduler.py` (reads `int` from Supabase — must cast to `str` before passing as `thread_id`). See AD-4. |
| Parked payload | Workers that set `stage=awaiting_*` must include `"created_at": datetime.now(timezone.utc).isoformat()` in the `pending` payload. The `clear_pending` logic uses this to enforce the 24h timeout (FR-5.2). |
| User data deletion | Any new Supabase table keyed by `chat_id` must have a corresponding `delete_user_data(chat_id)` call in the deletion utility. Ensures GDPR-style right-to-erasure covers all tables, not just legacy ones. |
| Embedding retrieval latency | Calls to `match_user_memories` and `match_episodic_memory` are on the hot path; they must complete within 200ms on the Supabase hosted instance. If latency exceeds this threshold, reduce `top_k` or add an index hint before adding more retrieval. |

---

## Stack

| Name | Version / note |
|---|---|
| Python | 3.12+ |
| LangGraph | (existing; pin at implementation) |
| `langchain-openai` | (existing) |
| `langchain-core` | (existing) |
| `supabase-py` | (existing) |
| `python-telegram-bot` | (existing; async-capable) |
| `langgraph-checkpoint-postgres` | NEW — Phase 1 |
| `psycopg[binary,pool]` | NEW — Phase 1 (async connection pool) |
| `groq` | NEW — Phase 2 (Whisper transcription) |
| `langfuse` | NEW — Phase 2 (tracing); **v3+ only** — import path changed from v2's `langfuse.callback` to `langfuse.langchain.CallbackHandler` |
| Supabase `pgvector` extension | NEW — Phase 3 (enable in Supabase dashboard) |
| Embedding provider | NEW — Phase 3; OpenAI `text-embedding-3-small` (1536-dim) or Ollama `nomic-embed-text` (768-dim); TBD |

---

## Structural Seed

### Graph flow

```mermaid
flowchart TD
    TG["Telegram / Cron trigger"] --> TI["telegram_in.py\n(async ainvoke)"]
    TI --> LS[load_state]

    subgraph Entry["Entry pipeline"]
        LS --> TC[trim_context] --> NI["normalize_input\n(+Whisper Phase 2)"] --> TR[triage]
    end

    TR -->|parked / cron / onboarding / payment| DW[direct worker]
    TR -->|active user + text/image| CL[classifier]
    CL -->|intent| WK[routed worker]

    DW --> MW{pref signal or\ncoaching intent?}
    WK --> MW

    MW -->|yes| MWN["memory_writer\n(save_memory + save_episode\nPhase 3/4)"]
    MW -->|no| END

    MWN --> END
    TI -->|state.reply| OUT["telegram_out / send_reply"]
```

### Memory layers (post Phase 4)

```mermaid
flowchart LR
    subgraph Supabase["Supabase (system of record)"]
        CP[(checkpoint\nAsyncPostgresSaver)]
        CL2[(clients)]
        PL[(progress_logs)]
        UM[("user_memories\n(pgvector)")]
        EP[("episodic_memory\n(pgvector)")]
    end

    subgraph Turn["Per-turn State"]
        WMem["Working memory\n(State TypedDict)"]
    end

    CP <-->|AsyncPostgresSaver\nPhase 1| WMem
    CL2 --> WMem
    UM -->|"top-k=5 retrieval\n(coach, Phase 3)"| WMem
    EP -->|"top-k=3 retrieval\n(coach, Phase 4)"| WMem
    WMem -->|"memory_writer\npost-reply"| UM
    WMem -->|"memory_writer\npost-reply"| EP
    WMem -->|logger node writes| PL
```

### New file additions by phase

```text
fitloop/
  db/
    user_memories.sql        # Phase 3 — pgvector table + match_user_memories RPC
    episodic_memory.sql      # Phase 4 — pgvector table + match_episodic_memory RPC
    memory_store.py          # Phase 3 — embed(), save_memory(), retrieve_relevant_memories()
    episodic_store.py        # Phase 4 — save_episode(), retrieve_relevant_episodes()
  utils/
    tracing.py               # Phase 2 — make_langfuse_handler()
    eval.py                  # Phase 5 — eval_coach_reply(), eval_classifier_route()
  prompts/
    eval_judge.md            # Phase 5 — judge prompt (versioned, frozen per comparison)
```

---

## Capability → Architecture Map

| Capability / FR | Lives in | Governed by |
|---|---|---|
| FR-1: Persistent checkpointing | `graph.py`, `telegram_in.py`, `cron/scheduler.py` | AD-5, AD-6 |
| FR-2: Voice input (Whisper) | `entry/normalize_input.py` | AD-2, AD-3 |
| FR-3: LangFuse tracing | `utils/tracing.py`, `telegram_in.py`, `cron/scheduler.py` | AD-10 |
| FR-4: Semantic memory (pgvector) | `db/memory_store.py`, `db/user_memories.sql` | AD-4, AD-7, AD-8, AD-9 |
| FR-5: Loop guardrails | `entry/triage.py`, `graph.py` (clear_pending) | AD-2, AD-5 |
| FR-6: Memory consolidation routing | `graph.py` (conditional edges) | AD-9 |
| FR-7: Episodic memory (pgvector) | `db/episodic_store.py`, `db/episodic_memory.sql` | AD-4, AD-7, AD-8, AD-9 |
| FR-8: Eval & quality scoring | `utils/eval.py`, `prompts/eval_judge.md` | AD-10, AD-11, AD-12 |

---

## Deferred

- **Specific embedding provider** (OQ-1): OpenAI `text-embedding-3-small` vs Ollama `nomic-embed-text`. Binds AD-8 (`EMBED_DIM`). **Must be decided and committed to `settings.py` before Phase 3 migration SQL is authored** — AD-8 prohibits re-opening after the migration is committed.
- **`MODEL_STRONG` specific model** (OQ-3): any Groq-hosted model stronger than Scout. Must be set before Phase 5 deploys. AD-11 requires only that it differs from `MODEL_FAST`.
- **Episode summarization** (OQ-4): heuristic truncation vs. dedicated LLM call. Assumption logged; does not affect any AD. Resolve only if heuristic quality is poor.
- **Episodic memory retention** (OQ-5): no cap for MVP. Operational concern; revisit at scale.
- **pgvector RPC SQL bodies**: the RPCs (`match_user_memories`, `match_episodic_memory`) are implementation detail; their signatures are constrained by AD-4 (`p_chat_id` mandatory).
- **Supabase connection pool size**: tunable at deploy time; not a build invariant.
- **Horizontal scaling**: FitAgent is single-process at current scale. `thread_id = chat_id` with `AsyncPostgresSaver` does not support concurrent processes for the same `chat_id`. Revisit before any multi-instance deploy.
