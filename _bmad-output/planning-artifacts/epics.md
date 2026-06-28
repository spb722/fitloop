---
stepsCompleted: ['step-01', 'step-02', 'step-03']
inputDocuments:
  - '_bmad-output/planning-artifacts/prds/prd-fitloop-2026-06-28/prd.md'
  - '_bmad-output/planning-artifacts/architecture/architecture-fitloop-2026-06-28/ARCHITECTURE-SPINE.md'
---

# fitloop - Epic Breakdown

## Overview

This document provides the complete epic and story breakdown for FitAgent — Agent Harness Upgrade, decomposing the requirements from the PRD and Architecture spine into implementable stories.

---

## Requirements Inventory

### Functional Requirements

FR-1.1: Replace the `MemorySaver` fallback in `graph.py` with a working `AsyncPostgresSaver` (package `langgraph-checkpoint-postgres`, import from `langgraph.checkpoint.postgres.aio`) pointed at `settings.DATABASE_URL`.
FR-1.2: Call the checkpointer's one-time `setup()` (table creation) idempotently on startup.
FR-1.3: When `DATABASE_URL` is unset (local/dev), fall back to `MemorySaver` with a `WARNING`-level log — preserve current dev ergonomics.
FR-1.4: Keep `thread_id` equal to `chat_id`. Verify cron invocation resolves to persisted state after the async migration.
FR-1.5: Invoke the graph with `graph.ainvoke(...)` (async). Wrap with `asyncio.run(...)` in `cron/scheduler.py`'s sync handler.

FR-2.1: In `entry/normalize_input.py`, when `audio_b64` is present and `text` is empty, transcribe with Groq Whisper, set `state["text"]` to the transcription, and clear `audio_b64`.
FR-2.2: Use `whisper-large-v3-turbo` via the `groq` Python client. Reuses `GROQ_API_KEY` — no new key needed.
FR-2.3: On transcription failure, set `text` to empty string and log at `WARNING` level. Do not raise; turn proceeds as empty-text message.
FR-2.4: Downstream nodes (classifier, all workers) need no changes — they read `state["text"]` unchanged.

FR-3.1: Add to `settings.py`: `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST` (default `https://cloud.langfuse.com`), and `ENABLE_TRACING = bool(LANGFUSE_PUBLIC_KEY)`.
FR-3.2: New `utils/tracing.py` exposes `make_langfuse_handler(chat_id: str, run_id: str)`, returning a `CallbackHandler` (from `langfuse.langchain`) or `None` when tracing disabled.
FR-3.3: Attach the handler per invocation in `telegram_in.py` and `cron/scheduler.py` via `config={"callbacks": [...], "configurable": {"thread_id": chat_id}}`.
FR-3.4: Tracing is a strict no-op (zero overhead, zero errors) when `LANGFUSE_PUBLIC_KEY` is unset.
FR-3.5: Update `.env.example` with all new LangFuse keys.

FR-4.1: New migration `db/user_memories.sql` creating `user_memories` table with `id`, `chat_id`, `mem_type`, `value`, `embedding` (vector(N)), `created_at`. Index on `(chat_id, mem_type)`.
FR-4.2: New `db/memory_store.py` with `embed(text)`, `save_memory(sb, chat_id, mem_type, value)` (upsert-by-delete), and `retrieve_relevant_memories(sb, chat_id, query, top_k=5)` calling Supabase RPC `match_user_memories`.
FR-4.3: Choose and pin embedding provider in `settings.py`: `EMBED_MODEL`, `EMBED_DIM`, `EMBED_BASE_URL`. Options: OpenAI `text-embedding-3-small` (1536-dim) or Ollama `nomic-embed-text` (768-dim). SQL VECTOR(N) must match `EMBED_DIM`.
FR-4.4: In `workers/memory_writer.py`, replace `store.put(...)` (InMemoryStore) with `save_memory(...)` (Supabase pgvector).
FR-4.5: In `workers/coach.py`, replace `store.search(...)` with `retrieve_relevant_memories(...)` and inject only top-k results into the prompt.
FR-4.6: `MemoryItem` type vocabulary (`training_pref`, `nutrition_pref`, `constraint`, `coaching_style`, `context`) maps to the `mem_type` column. No schema change to `schemas.py`.

FR-5.1: Set explicit `recursion_limit=25` on each graph invocation in `telegram_in.py` and `cron/scheduler.py`. Log stop reason at `WARNING` when limit is hit.
FR-5.2: In `entry/triage.py`, when routing a parked stage, check `state.get("pending", {}).get("created_at")`. If >24h old (configurable via `settings.PENDING_TIMEOUT_HOURS`), route to new `clear_pending` node. `clear_pending` resets `stage` to `active`, clears `pending`, and returns a system message. Workers parking a flow must include `"created_at": datetime.now(timezone.utc).isoformat()` in the `pending` payload.
FR-5.3: For operations with expected latency >2s (Whisper, image analysis), send a Telegram `typing` chat action before the slow call. Implement after Phase 3 timing data confirms threshold. Use chat action, not a text message.

FR-6.1: Keep the existing keyword fast-path in `_should_run_memory_writer` (`graph.py`) for the loggers.
FR-6.2: Also route to `memory_writer` when `intent` ∈ {`coaching`, `progress`, `checkin_reply`}. Verify existing static `coach → memory_writer` edge aligns.
FR-6.3: `memory_writer` must return `{}` and must never overwrite the prior worker's `reply`.

FR-7.1: New migration `db/episodic_memory.sql` creating `episodic_memory` table with `id`, `chat_id`, `summary`, `key_topics` (text[]), `embedding` (vector(N) — same dimension as `user_memories`), `created_at`. Index on `chat_id`.
FR-7.2: New `db/episodic_store.py` with `save_episode(sb, chat_id, summary, key_topics)` and `retrieve_relevant_episodes(sb, chat_id, query, top_k=3)` calling RPC `match_episodic_memory`.
FR-7.3: `workers/memory_writer.py` saves an episode after coaching-class turns (`intent` ∈ {`coaching`, `progress`, `checkin_reply`}). Heuristic summary: truncate/join user message + coach reply to ≤300 characters.
FR-7.4: In `workers/coach.py`, retrieve relevant episodes and include them in the system prompt so the coach can reference past events.

FR-8.0: Before Phase 5 work begins, set `MODEL_STRONG` in `settings.py` to a model genuinely stronger than `MODEL_FAST`. Document the choice in `settings.py` comments.
FR-8.1: Curate a frozen golden eval set of 30–50 representative coach interactions from Phase 2 LangFuse traces. Store as `tests/fixtures/golden_coach_set.json`. Each entry: `id`, `user_message`, `profile_snapshot`, `expected_themes`.
FR-8.2: Freeze the golden set before the first baseline run. Inputs must not change between baseline and post-tuning runs.
FR-8.3: New `utils/eval.py` with async eval functions (no-ops when `ENABLE_TRACING` is false): `eval_coach_reply()` (LLM-as-judge, 1–5 scale, posts to LangFuse) and `eval_classifier_route()` (deterministic, logs misroutes as score 0).
FR-8.4: Judge prompt in `prompts/eval_judge.md`. Freeze judge model (`MODEL_STRONG`) and prompt across a baseline→tuning comparison. Embed prompt file hash in LangFuse score metadata.
FR-8.5: Run all eval tasks out-of-band (fire-and-forget async) — never add latency to the user reply.

---

### NonFunctional Requirements

NFR-1: **`chat_id` isolation.** Scope every new query (pgvector RPCs, all new tables) by `chat_id`. Supabase RPCs must accept and enforce a mandatory `p_chat_id` parameter. Add a cross-user isolation test per new table.
NFR-2: **Backward compatibility.** Each phase ships independently without breaking others. A phase with missing env vars degrades to current behavior without raising.
NFR-3: **Latency.** No upgrade may add perceptible latency to the synchronous user reply. Retrieval embeddings are the only hot-path calls — they must be top-k bounded and complete within 200ms.
NFR-4: **Cost control.** `MODEL_STRONG` used only for eval (out-of-band). Ollama option available for zero-cost local embedding development.
NFR-5: **Secrets via env only.** New keys (`LANGFUSE_*`, `OPENAI_API_KEY` or `OLLAMA_BASE_URL`, `EMBED_MODEL`, `EMBED_DIM`) in `.env` / `settings.py`, never hardcoded. Update `.env.example`.
NFR-6: **Prompts in `/prompts`.** New prompts (`eval_judge.md`, `episode_summarizer.md` if upgraded) live in `prompts/*.md`, not inline in Python.
NFR-7: **Data deletion.** Cover new per-user tables (`user_memories`, `episodic_memory`) with on-request user-data deletion (`chat_id`-scoped delete of all rows).

---

### Additional Requirements

Architecture-derived technical requirements that affect implementation:

- **Single flat StateGraph (AD-1):** No supervisor nodes, sub-graphs, or worker-to-worker calls. One entry pipeline, one triage gate, one worker per turn.
- **State mutation protocol (AD-2):** Every node returns only the keys it changes. `messages` is append-only via `operator.add`. Only the routed worker sets `reply`; `memory_writer` always returns `{}`.
- **LLM decides, code executes (AD-3):** Every LLM call must use `.with_structured_output(PydanticSchema)`. Code executes all DB writes, arithmetic, and reply formatting.
- **`chat_id` as `str` at all ingress (AD-4):** Cast to `str` at both `telegram_in.py` and `cron/scheduler.py` (reads `int` from Supabase). A type mismatch silently splits conversation history in the checkpointer.
- **Async invocation everywhere after Phase 1 (AD-5):** `cron/scheduler.py` must switch from `graph.invoke()` to `asyncio.run(graph.ainvoke(...))`. No sync `graph.invoke()` anywhere with `AsyncPostgresSaver`.
- **Checkpointer lifecycle (AD-6):** Bot uses `AsyncConnectionPool` (held for process lifetime, `kwargs={"autocommit": True}`); cron uses `async with from_conn_string()` per run. Production startup assertion: if `DATABASE_URL` absent in production, log and exit — no silent fallback.
- **Remove `BaseStore` injection in Phase 3 (AD-7):** Drop `store: BaseStore` from `coach_node` and `memory_writer_node`. Remove `InMemoryStore` from `graph.compile(store=...)`.
- **`EMBED_DIM` must be a resolved constant before Phase 3 migration SQL is written (AD-8):** Once the Phase 3 migration is committed, `EMBED_DIM` is frozen. Phase 4 inherits it unchanged.
- **Memory writes always post-reply (AD-9):** `memory_writer` is the only node writing to pgvector tables. Runs only after `reply` is set (final node in turn).
- **LangFuse as strict no-op side-car (AD-10):** Returns `None` when key absent; no LangFuse code may raise in the reply path; eval scores are fire-and-forget.
- **Eval out-of-band; `MODEL_STRONG ≠ MODEL_FAST` (AD-11):** Eval functions are async and fire-and-forget. Judge model must differ from coach model. Judge prompt hash embedded in LangFuse score metadata.
- **Prompts in `prompts/*.md` only (AD-12):** No prompt content inline in Python. New files: `prompts/eval_judge.md` (Phase 5).
- **Dependency direction:** `db/` and `utils/` may not import from `workers/`, `agents/`, `channel/`, or `graph.py`. `graph.py` is the only file that imports from both `workers/` and `agents/`.
- **Worker structure convention:** `workers/<name>.py` + `prompts/<name>.md` + Pydantic schema in `schemas.py`.
- **Parked payload `created_at`:** Workers setting `stage=awaiting_*` must include `"created_at": datetime.now(timezone.utc).isoformat()` in `pending`.
- **User data deletion:** Any new Supabase table keyed by `chat_id` needs a corresponding `delete_user_data(chat_id)` call.

---

### UX Design Requirements

No UX design contract found — FitAgent is a Telegram bot (text channel); no visual UI.

---

### FR Coverage Map

FR-1.1: Epic 1 — Replace MemorySaver with AsyncPostgresSaver pointed at DATABASE_URL
FR-1.2: Epic 1 — Idempotent checkpointer setup() on startup
FR-1.3: Epic 1 — Dev fallback to MemorySaver with WARNING log when DATABASE_URL unset
FR-1.4: Epic 1 — thread_id = chat_id; verify cron resolves to persisted state post-migration
FR-1.5: Epic 1 — All invocations via ainvoke(); cron wraps with asyncio.run()
FR-2.1: Epic 2 — Whisper transcription in normalize_input when audio_b64 present
FR-2.2: Epic 2 — whisper-large-v3-turbo via groq client; reuses GROQ_API_KEY
FR-2.3: Epic 2 — Transcription failure: set text="", log WARNING, don't raise
FR-2.4: Epic 2 — Downstream nodes unchanged; read state["text"] as normal
FR-3.1: Epic 2 — Add LANGFUSE_* keys + ENABLE_TRACING to settings.py
FR-3.2: Epic 2 — New utils/tracing.py with make_langfuse_handler()
FR-3.3: Epic 2 — Attach handler per invocation in telegram_in.py and cron/scheduler.py
FR-3.4: Epic 2 — Strict no-op when LANGFUSE_PUBLIC_KEY unset
FR-3.5: Epic 2 — Update .env.example with all new LangFuse keys
FR-4.1: Epic 3 — db/user_memories.sql: table + (chat_id, mem_type) index + match_user_memories RPC
FR-4.2: Epic 3 — db/memory_store.py: embed(), save_memory() upsert-by-delete, retrieve_relevant_memories()
FR-4.3: Epic 3 — Pin embedding provider in settings.py: EMBED_MODEL, EMBED_DIM, EMBED_BASE_URL
FR-4.4: Epic 3 — memory_writer.py: replace store.put() with save_memory()
FR-4.5: Epic 3 — coach.py: replace store.search() with retrieve_relevant_memories(); inject top-k
FR-4.6: Epic 3 — MemoryItem vocab maps to mem_type column; no schema change
FR-5.1: Epic 3 — recursion_limit=25 on every graph invocation; log WARNING on stop
FR-5.2: Epic 3 — clear_pending node + 24h timeout check in triage.py; created_at in pending payload
FR-5.3: Epic 3 — typing chat action before slow ops (>2s); implement after Phase 3 timing data
FR-6.1: Epic 3 — Keep keyword fast-path in _should_run_memory_writer
FR-6.2: Epic 3 — Route to memory_writer on intent ∈ {coaching, progress, checkin_reply}
FR-6.3: Epic 3 — memory_writer returns {}; never overwrites prior reply
FR-7.1: Epic 4 — db/episodic_memory.sql: table + chat_id index + match_episodic_memory RPC
FR-7.2: Epic 4 — db/episodic_store.py: save_episode(), retrieve_relevant_episodes()
FR-7.3: Epic 4 — memory_writer saves episode on coaching-class turns; heuristic ≤300-char summary
FR-7.4: Epic 4 — coach.py retrieves relevant episodes and injects into system prompt
FR-8.0: Epic 5 — Set MODEL_STRONG to model stronger than MODEL_FAST before Phase 5
FR-8.1: Epic 5 — Curate + freeze golden eval set at tests/fixtures/golden_coach_set.json
FR-8.2: Epic 5 — Commit fixture + baseline scores together before first baseline run
FR-8.3: Epic 5 — utils/eval.py: eval_coach_reply() + eval_classifier_route(); fire-and-forget async
FR-8.4: Epic 5 — prompts/eval_judge.md; frozen judge model + prompt; hash in LangFuse score metadata
FR-8.5: Epic 5 — All eval tasks out-of-band; never add latency to user reply

NFR-1 (chat_id isolation): embedded as AC in every epic; isolation test per new table in Epics 3–4
NFR-2 (backward compat): embedded as AC in every epic (missing env vars degrade, never raise)
NFR-3 (latency): Epic 3 retrieval hot-path stories (≤200ms, top_k bounded)
NFR-4 (cost): Epic 5 MODEL_STRONG scope constraint (eval only, never live path)
NFR-5 (secrets via env): embedded in every epic touching settings.py
NFR-6 (prompts in files): Epic 5 eval_judge.md story
NFR-7 (data deletion): Epic 3 (user_memories) + Epic 4 (episodic_memory)

---

## Epic List

### Epic 1: Durable Conversations
FitAgent survives process restarts without losing any user state — mid-onboarding flows, parked confirm flows, and conversation history all resume exactly where they left off.
**FRs covered:** FR-1.1, FR-1.2, FR-1.3, FR-1.4, FR-1.5

### Epic 2: Voice Input & Run Observability
Users can send voice messages to the coach (transcribed via Whisper before any downstream node sees the message). Every Telegram and cron run is fully traced in LangFuse — nodes, latency, tokens — grouped by user session.
**FRs covered:** FR-2.1, FR-2.2, FR-2.3, FR-2.4, FR-3.1, FR-3.2, FR-3.3, FR-3.4, FR-3.5

### Epic 3: Personalized Memory & Reliable Loops
The coach retrieves semantically relevant user preferences (training style, diet constraints, coaching style) for every reply instead of losing them on restart. Parked flows time out automatically rather than getting stuck. Memory saves happen on coaching/progress/checkin turns, not just on preference keywords.
**FRs covered:** FR-4.1, FR-4.2, FR-4.3, FR-4.4, FR-4.5, FR-4.6, FR-5.1, FR-5.2, FR-5.3, FR-6.1, FR-6.2, FR-6.3

### Epic 4: Episodic Memory
The coach can reference past events from the user's history ("given your shoulder issue last month…"). Significant coaching interactions are summarized and retrieved by semantic similarity, not just kept in a 10-turn window.
**FRs covered:** FR-7.1, FR-7.2, FR-7.3, FR-7.4

### Epic 5: Coach Quality Measurement
The team can measure coach quality before and after a prompt change against a frozen golden eval set. Every run is scored automatically out-of-band via LangFuse. Score deltas are attributable to prompt changes, not traffic drift.
**FRs covered:** FR-8.0, FR-8.1, FR-8.2, FR-8.3, FR-8.4, FR-8.5

---

## Epic 1: Durable Conversations

FitAgent survives process restarts without losing any user state — mid-onboarding flows, parked confirm flows, and conversation history all resume exactly where they left off.

### Story 1.1: Implement Postgres Checkpointer in graph.py

As a developer deploying FitAgent,
I want `graph.py` to support an async Postgres-backed checkpointer,
So that the graph can be compiled with durable state in production while still using in-memory state for local dev and tests.

**Acceptance Criteria:**

**Given** `DATABASE_URL` is set and an `AsyncPostgresSaver` is passed in
**When** `build_graph_async(checkpointer)` is called
**Then** it returns a compiled graph using that checkpointer

**Given** `DATABASE_URL` is unset (local dev / CI)
**When** `build_graph()` is called (the existing sync path)
**Then** the graph compiles with `MemorySaver`
**And** logs one `WARNING`-level message noting the fallback

**Given** `ENV=production` and `DATABASE_URL` is absent at startup
**When** the process initialises
**Then** it logs an error and exits rather than silently falling back to `MemorySaver`

**Given** a fresh Postgres database with no checkpoint tables
**When** `await checkpointer.setup()` is called
**Then** the required tables are created without error

**Given** checkpoint tables already exist
**When** `await checkpointer.setup()` is called again
**Then** it completes without error (idempotent — safe to call on every startup)

**Given** the existing test suite imports `build_graph()`
**When** tests run
**Then** all existing tests continue to pass without modification

### Story 1.2: Connect Bot Process to Persistent Graph

As a Telegram user mid-way through onboarding or a parked flow,
I want my conversation state to survive a bot restart,
So that I don't have to start over every time the server redeploys.

**Acceptance Criteria:**

**Given** `DATABASE_URL` is set
**When** the bot starts up (in `telegram_in.py`)
**Then** an `AsyncConnectionPool` is created once with `kwargs={"autocommit": True}` and held for the lifetime of the process — not per message

**Given** a Telegram message arrives with an integer `chat_id`
**When** `_handle_message` processes it
**Then** `chat_id` is cast to `str` before it is used as `thread_id` in the graph config

**Given** a user was mid-onboarding (`stage=onboarding`) before the bot restarted
**When** they send their next message after the restart
**Then** `state.stage` is still `"onboarding"` — not reset to default

**Given** a user had a parked flow (`stage=awaiting_meal_confirm`) before the bot restarted
**When** they send their next message after the restart
**Then** `state.pending` is restored
**And** the triage gate routes them back into the confirm flow correctly

**Given** `graph.get_state(config)` is called for an existing `chat_id` immediately after a restart
**When** the call completes
**Then** it returns the prior snapshot — not an empty state

### Story 1.3: Connect Cron to Persistent Graph

As a FitAgent user who receives proactive check-ins,
I want the cron scheduler to read and write the same persistent state as the Telegram bot,
So that my proactive messages are aware of my current conversation state and history.

**Acceptance Criteria:**

**Given** `DATABASE_URL` is set
**When** `invoke_cron_for_user` runs
**Then** it opens an `async with AsyncPostgresSaver.from_conn_string(DATABASE_URL)` context for the duration of that single run — not a shared long-lived pool

**Given** `user["chat_id"]` is read from Supabase as an integer
**When** it is passed to the graph invocation as `thread_id`
**Then** it is cast to `str` first — the same `thread_id` format the bot uses

**Given** a user has existing conversation state (e.g. `stage=active`, recent messages)
**When** the cron job fires for that user
**Then** the cron invocation reads from the same persisted checkpoint as Telegram messages (same `thread_id`, same data)

**Given** `invoke_cron_for_user` is called
**When** the async graph invocation runs
**Then** it uses `asyncio.run(graph.ainvoke(...))` — not `graph.invoke(...)`

**Given** the cron run completes (successfully or with an error)
**When** the `async with` context exits
**Then** the database connection is cleanly closed with no leaked connections

---

## Epic 2: Voice Input & Run Observability

Users can send voice messages to the coach (transcribed via Whisper before any downstream node sees the message). Every Telegram and cron run is fully traced in LangFuse — nodes, latency, tokens — grouped by user session.

### Story 2.1: Transcribe Voice Notes with Whisper

As a Telegram user,
I want to send a voice note and have the bot understand it,
So that I can log meals or ask the coach questions hands-free.

**Acceptance Criteria:**

**Given** a message arrives with `audio_b64` set and `text` empty
**When** `normalize_input` runs
**Then** it transcribes the audio via Groq `whisper-large-v3-turbo` (using the existing `GROQ_API_KEY`), sets `state["text"]` to the transcription, and clears `audio_b64`

**Given** a voice note saying "log my breakfast, two eggs and toast"
**When** the turn completes
**Then** the transcribed text routes through the normal pipeline and produces a logged meal entry

**Given** a message arrives with `text` already populated (typed message, no audio)
**When** `normalize_input` runs
**Then** transcription is skipped and `text` is left unchanged

**Given** a corrupt, empty, or unreadable audio payload
**When** transcription is attempted
**Then** the error is swallowed, `text` is set to `""`, a `WARNING` is logged, and the node does not raise

**Given** transcription failed and `text` is empty
**When** the turn proceeds
**Then** it routes via the existing empty-text echo/redirect path without crashing the graph

**Given** the classifier and all downstream workers
**When** they read `state["text"]`
**Then** they require no code changes — they consume transcribed text identically to typed text

### Story 2.2: Add LangFuse Tracing Handler

As an operator of FitAgent,
I want a tracing handler factory that activates only when LangFuse keys are present,
So that I can observe runs in production without adding any risk or latency when tracing is off.

**Acceptance Criteria:**

**Given** the settings module
**When** it loads
**Then** `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST` (default `https://cloud.langfuse.com`), and `ENABLE_TRACING = bool(LANGFUSE_PUBLIC_KEY)` are all available

**Given** `LANGFUSE_PUBLIC_KEY` is set
**When** `make_langfuse_handler(chat_id, run_id)` is called
**Then** it returns a `CallbackHandler` (imported from `langfuse.langchain`) with `session_id=chat_id`, `user_id=chat_id`, and `run_id` as a tag

**Given** `LANGFUSE_PUBLIC_KEY` is unset
**When** `make_langfuse_handler(...)` is called
**Then** it returns `None` and performs no network or initialization work

**Given** the tracing module is imported and used
**When** any tracing call runs
**Then** no tracing code path can raise an exception that surfaces to the user reply path

**Given** the `.env.example` file
**When** it is reviewed after this story
**Then** it documents `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, and `LANGFUSE_HOST`

### Story 2.3: Attach Tracing to Bot and Cron Runs

As an operator of FitAgent,
I want every Telegram and cron run to emit a LangFuse trace when tracing is enabled,
So that I can see the node tree, per-node latency, and token counts grouped by user.

**Acceptance Criteria:**

**Given** `ENABLE_TRACING` is true
**When** a Telegram message is handled in `telegram_in.py`
**Then** the handler from `make_langfuse_handler(...)` is attached via `config={"callbacks": [handler], "configurable": {"thread_id": chat_id}}` for that invocation

**Given** `ENABLE_TRACING` is true
**When** a cron run executes in `cron/scheduler.py`
**Then** a handler is attached the same way so proactive runs are also traced

**Given** a single Telegram message is processed with tracing on
**When** the trace is viewed in LangFuse
**Then** it shows the node tree, per-node latency, and token counts, grouped by `chat_id` in the session view

**Given** `LANGFUSE_PUBLIC_KEY` is unset
**When** messages and cron runs execute
**Then** the `callbacks` list is empty and behavior is byte-for-byte identical to pre-tracing behavior (no overhead, no errors)

**Given** LangFuse is unreachable or returns an error mid-run
**When** a message is processed
**Then** the user still receives their reply normally — the tracing failure does not block or delay the reply

---

## Epic 3: Personalized Memory & Reliable Loops

The coach retrieves semantically relevant user preferences (training style, diet constraints, coaching style) for every reply instead of losing them on restart. Parked flows time out automatically rather than getting stuck. Memory saves happen on coaching/progress/checkin turns, not just on preference keywords.

### Story 3.1: Pin Embedding Provider & Create user_memories Table

As a developer,
I want the embedding provider pinned in settings and the `user_memories` pgvector table created to match,
So that every later memory story builds on one frozen vector dimension that can never drift.

**Acceptance Criteria:**

**Given** the settings module
**When** it loads
**Then** `EMBED_MODEL`, `EMBED_DIM`, and `EMBED_BASE_URL` are defined (e.g. OpenAI `text-embedding-3-small`/1536 or Ollama `nomic-embed-text`/768)
**And** `.env.example` documents them

**Given** the chosen `EMBED_DIM`
**When** `db/user_memories.sql` is authored
**Then** the `embedding` column is declared `vector(N)` where N exactly equals `EMBED_DIM` — no mismatch

**Given** the Supabase `pgvector` extension is enabled
**When** `db/user_memories.sql` is applied
**Then** a `user_memories` table exists with columns `id` (uuid PK), `chat_id` (text, not null), `mem_type` (text), `value` (text), `embedding` (vector(N)), `created_at` (timestamptz default now())
**And** an index on `(chat_id, mem_type)`

**Given** the Phase 3 migration is committed
**When** any later story (including Epic 4) needs an embedding dimension
**Then** it reads `EMBED_DIM` from settings and does not redefine or re-open it (AD-8 freeze)

**Given** `EMBED_DIM` would need to change after first write
**When** that situation is considered
**Then** the migration file documents that changing it requires a full re-embed migration, not a settings edit

### Story 3.2: Build Semantic Memory Store Module

As a developer,
I want a `db/memory_store.py` module that embeds, saves, and retrieves user memories with strict `chat_id` isolation,
So that the coach and memory writer have one safe, tested interface to the pgvector store.

**Acceptance Criteria:**

**Given** a text string
**When** `embed(text)` is called
**Then** it returns a `list[float]` of length `EMBED_DIM` from the configured embedding endpoint

**Given** a `(chat_id, mem_type)` pair and a value
**When** `save_memory(sb, chat_id, mem_type, value)` is called
**Then** any prior row at `(chat_id, mem_type)` is deleted and a new row is inserted with a fresh embedding — preserving one-per-type merge semantics

**Given** a query string and a `chat_id`
**When** `retrieve_relevant_memories(sb, chat_id, query, top_k=5)` is called
**Then** it returns up to `top_k` rows as `[{mem_type, value, similarity}]` ordered by cosine similarity, via the Supabase RPC `match_user_memories(query_embedding, p_chat_id, match_count)`

**Given** the `match_user_memories` RPC
**When** it is defined
**Then** `p_chat_id` is a mandatory parameter and the query filters on it — no row for any other `chat_id` can be returned

**Given** two users A and B each with saved memories
**When** `retrieve_relevant_memories` is called for user A
**Then** an isolation test confirms zero rows belonging to user B are returned (NFR-1)

**Given** the `MemoryItem` type vocabulary in `schemas.py` (`training_pref`, `nutrition_pref`, `constraint`, `coaching_style`, `context`)
**When** memories are saved
**Then** those values map directly to the `mem_type` column with no schema change

**Given** a user-data deletion request
**When** the deletion utility runs
**Then** a `chat_id`-scoped delete removes all that user's `user_memories` rows (NFR-7)

### Story 3.3: Migrate Coach & Memory Writer to pgvector

As a FitAgent user,
I want my stated preferences to survive restarts and reach the coach only when relevant,
So that coaching replies stay personalized without dumping my whole preference history into every prompt.

**Acceptance Criteria:**

**Given** `workers/memory_writer.py`
**When** it saves a preference
**Then** it calls `save_memory(...)` from `db/memory_store.py` instead of `store.put(...)` (InMemoryStore)
**And** the `store: BaseStore` parameter is removed from `memory_writer_node`

**Given** `workers/coach.py`
**When** it builds a reply
**Then** it calls `retrieve_relevant_memories(...)` for the current message and injects only the top-k results into the prompt
**And** the `store: BaseStore` parameter is removed from `coach_node`

**Given** `graph.py`
**When** the graph is compiled
**Then** `InMemoryStore` is removed from `compile(store=...)` and `store` is no longer passed to any node (AD-7)

**Given** a user states "I hate running" and the process later restarts
**When** they ask a related coaching question after the restart
**Then** the coach reply reflects that preference — proving it persisted to pgvector

**Given** a user with many saved preferences
**When** a coaching turn runs
**Then** only the top-k most relevant preferences appear in the coach prompt (verifiable in the LangFuse trace)
**And** retrieval stays within the ≤200ms hot-path budget (NFR-3)

### Story 3.4: Loop Guardrails — Recursion Cap & Pending Timeout

As a FitAgent user,
I want abandoned half-finished flows to clear themselves and the bot to never get stuck looping,
So that a forgotten confirmation or a pathological input never traps my conversation.

**Acceptance Criteria:**

**Given** any graph invocation in `telegram_in.py` and `cron/scheduler.py`
**When** the graph is invoked
**Then** an explicit `recursion_limit` (default 25) is set
**And** hitting it logs the stop reason at `WARNING` level

**Given** a deliberately pathological input
**When** it is processed
**Then** the graph stops at the recursion limit and logs a `WARNING` rather than running unbounded

**Given** a worker that parks a flow (sets `stage=awaiting_*`)
**When** it writes the `pending` payload
**Then** the payload includes `"created_at": datetime.now(timezone.utc).isoformat()` — applied to `meal_logger`, `weight_logger`, and `workout_logger`

**Given** a parked stage whose `pending.created_at` is more than `PENDING_TIMEOUT_HOURS` (default 24, in settings) in the past
**When** the user's next message arrives and `triage` runs
**Then** it routes to a new `clear_pending` node that resets `stage` to `active`, clears `pending`, and returns the system message "I've cleared your earlier draft — feel free to start again."

**Given** a user triggered a parked flow and never replied
**When** they send a new message more than 24h later
**Then** the parked flow is auto-cleared and the new message routes normally

**Given** a parked stage whose `pending.created_at` is within the timeout window
**When** the user replies
**Then** the flow resumes normally — no premature clearing

**Given** an operation with expected latency >2s (Whisper transcription, image analysis)
**When** status-feedback is implemented (after Phase 3 timing data confirms which operations qualify)
**Then** a Telegram `typing` chat action is sent before the slow call — a chat action, not a text message

### Story 3.5: Expand Memory Consolidation Routing

As a FitAgent user,
I want the bot to learn from normal coaching conversations, not just keyword-tagged messages,
So that my preferences and context build up naturally over time without spurious entries from one-off logs.

**Acceptance Criteria:**

**Given** the existing keyword fast-path in `_should_run_memory_writer` (`graph.py`)
**When** a logger turn with a preference keyword runs
**Then** that fast-path still routes to `memory_writer` (unchanged behavior, FR-6.1)

**Given** a turn whose `intent` ∈ {`coaching`, `progress`, `checkin_reply`}
**When** routing is decided after the worker
**Then** the graph routes to `memory_writer` even with no keyword signal
**And** the existing static `coach → memory_writer` edge is verified to align

**Given** `memory_writer` runs
**When** it completes
**Then** it returns `{}` and never overwrites the prior worker's `reply` (AD-2, FR-6.3)

**Given** a coaching turn with no keyword signal
**When** it completes
**Then** preference extraction runs (and episode save, once Epic 4 is live)

**Given** a one-off log entry such as "ate dal today"
**When** it completes
**Then** it does not produce a spurious preference entry

---

## Epic 4: Episodic Memory

The coach can reference past events from the user's history ("given your shoulder issue last month…"). Significant coaching interactions are summarized and retrieved by semantic similarity, not just kept in a 10-turn window.

### Story 4.1: Create episodic_memory Table & Store Module

As a developer,
I want an `episodic_memory` pgvector table and a `db/episodic_store.py` module that inherits the frozen embedding dimension,
So that past events can be saved and retrieved by similarity with the same isolation guarantees as user memories.

**Acceptance Criteria:**

**Given** `EMBED_DIM` is already pinned in settings (from Epic 3)
**When** `db/episodic_memory.sql` is authored
**Then** the `embedding` column is `vector(N)` where N equals the same `EMBED_DIM` — no new or re-opened dimension (AD-8)

**Given** the Supabase `pgvector` extension is enabled
**When** `db/episodic_memory.sql` is applied
**Then** an `episodic_memory` table exists with columns `id` (uuid PK), `chat_id` (text), `summary` (text), `key_topics` (text[]), `embedding` (vector(N)), `created_at` (timestamptz)
**And** an index on `chat_id`

**Given** a summary and a list of key topics
**When** `save_episode(sb, chat_id, summary, key_topics)` is called
**Then** it embeds the `summary` and inserts a new row scoped to `chat_id`

**Given** a query string and a `chat_id`
**When** `retrieve_relevant_episodes(sb, chat_id, query, top_k=3)` is called
**Then** it returns up to `top_k` episodes via the Supabase RPC `match_episodic_memory(query_embedding, p_chat_id, match_count)`

**Given** the `match_episodic_memory` RPC
**When** it is defined
**Then** `p_chat_id` is a mandatory parameter and the query filters on it — no row for any other `chat_id` can be returned

**Given** two users A and B each with saved episodes
**When** `retrieve_relevant_episodes` is called for user A
**Then** an isolation test confirms zero episodes belonging to user B are returned (NFR-1)

**Given** a user-data deletion request
**When** the deletion utility runs
**Then** a `chat_id`-scoped delete removes all that user's `episodic_memory` rows (NFR-7)

### Story 4.2: Save Episodes After Coaching Turns

As a FitAgent user,
I want my meaningful coaching interactions remembered as events,
So that the coach can build a history of what we've actually discussed.

**Acceptance Criteria:**

**Given** a turn whose `intent` ∈ {`coaching`, `progress`, `checkin_reply`}
**When** `memory_writer` runs after the reply
**Then** it calls `save_episode(...)` to store an episode for that turn

**Given** a coaching turn
**When** the episode summary is generated
**Then** it uses the heuristic of truncating/joining the user message and coach reply to ≤300 characters (no dedicated LLM summarizer call for MVP)

**Given** `memory_writer` is the node performing the save
**When** an episode is written
**Then** no worker calls `save_episode(...)` directly — only `memory_writer` writes to `episodic_memory` (AD-9), and it runs post-reply

**Given** a non-coaching turn (e.g. a one-off meal log)
**When** it completes
**Then** no episode is saved

**Given** `memory_writer` saves an episode
**When** it returns
**Then** it still returns `{}` and does not overwrite the prior worker's `reply` (AD-2)

**Given** the episode save fails (e.g. embedding endpoint error)
**When** `memory_writer` runs
**Then** the error is logged and swallowed — the user's reply is unaffected

### Story 4.3: Coach Recalls Relevant Past Events

As a FitAgent user,
I want the coach to reference relevant things from my past when it helps,
So that advice feels continuous and personal rather than starting from scratch each time.

**Acceptance Criteria:**

**Given** a coaching message
**When** `coach.py` builds its reply
**Then** it calls `retrieve_relevant_episodes(...)` (top_k=3) for the current message and injects the results into the system prompt

**Given** a user mentioned a shoulder injury in an earlier turn (saved as an episode)
**When** they later ask a coaching question on a related topic
**Then** the coach's context includes that episode (verifiable via the LangFuse trace)
**And** the reply can reference it

**Given** episode retrieval runs on the coach hot path
**When** it executes
**Then** it is bounded to top_k=3 and respects the ≤200ms retrieval budget (NFR-3)

**Given** a user with no relevant past episodes
**When** a coaching turn runs
**Then** retrieval returns nothing and the coach replies normally without errors

**Given** episode retrieval is scoped to the user
**When** it runs
**Then** it uses the mandatory `p_chat_id` RPC parameter so only that user's episodes are eligible

---

## Epic 5: Coach Quality Measurement

The team can measure coach quality before and after a prompt change against a frozen golden eval set. Every run is scored automatically out-of-band via LangFuse. Score deltas are attributable to prompt changes, not traffic drift.

### Story 5.1: Set MODEL_STRONG & Author Judge Prompt

As a developer,
I want a genuinely stronger judge model configured and a versioned judge prompt in place,
So that coach replies can be scored without self-preference bias before any eval code runs.

**Acceptance Criteria:**

**Given** `settings.py` currently sets `MODEL_STRONG` equal to `MODEL_FAST` (both Scout)
**When** this story completes
**Then** `MODEL_STRONG` is set to a Groq-hosted model genuinely stronger than `MODEL_FAST`, with a comment documenting the choice

**Given** the eval judge will use `MODEL_STRONG`
**When** the judge runs
**Then** `MODEL_STRONG` ≠ `MODEL_FAST` (the coach model) — enforced so the judge never grades its own model family (AD-11)

**Given** the prompts directory
**When** this story completes
**Then** `prompts/eval_judge.md` exists containing the judge instructions (relevance + specificity on a 1–5 scale), loaded from file — never inlined in Python (AD-12, NFR-6)

**Given** `MODEL_STRONG` is reserved for eval
**When** the live reply path runs
**Then** `MODEL_STRONG` is never used in any synchronous user-facing call (NFR-4)

### Story 5.2: Curate & Freeze Golden Eval Set

As a developer measuring coach quality,
I want a frozen golden set of real coach interactions committed as a fixture,
So that baseline and post-tuning runs use byte-identical inputs and the score delta reflects only the prompt change.

**Acceptance Criteria:**

**Given** Phase 2 LangFuse traces are available (Epic 2 is live)
**When** the golden set is curated
**Then** it contains 30–50 representative coach interactions covering at minimum vague questions, progress questions, and plan-change requests

**Given** the curated set
**When** it is stored
**Then** it lives at `tests/fixtures/golden_coach_set.json`, each entry having `id`, `user_message`, `profile_snapshot`, and `expected_themes` (qualitative labels)

**Given** the golden set is finalized
**When** the first baseline run is about to occur
**Then** the set is frozen — existing entries are never altered afterward; coverage gaps are added as a new versioned block, run separately

**Given** the freeze requirement
**When** the fixture is committed
**Then** `golden_coach_set.json` and its baseline score output are committed together so a future re-run is provably using the same set (FR-8.2)

**Given** the `profile_snapshot` in each entry
**When** baseline and post-tuning runs execute
**Then** the user context is held identical across both runs — not just the message text

### Story 5.3: Build Out-of-Band Eval Functions & Verify Comparison Loop

As a developer tuning the coach,
I want out-of-band eval functions that score the coach and classifier and a working before/after comparison,
So that I can prove a prompt change improved quality without ever slowing a user reply.

**Acceptance Criteria:**

**Given** a new `utils/eval.py`
**When** it is implemented
**Then** `eval_coach_reply(trace_id, user_message, coach_reply)` uses `MODEL_STRONG` as an LLM-as-judge, scores relevance + specificity on a 1–5 scale, flags scores ≤2 for review, and posts the score to LangFuse

**Given** `eval_classifier_route(trace_id, user_message, routed_to, expected_to)`
**When** a misroute occurs
**Then** it performs a deterministic check and logs the misroute as a LangFuse score of 0

**Given** `ENABLE_TRACING` is false
**When** any `eval_*` function is called
**Then** it is a no-op (eval depends on LangFuse being active)

**Given** the eval functions
**When** they are invoked from `_handle_message` or `invoke_cron_for_user`
**Then** they run fire-and-forget async and are never awaited inline — adding zero latency to the user reply (FR-8.5, AD-11)

**Given** a judge score is posted
**When** it is recorded in LangFuse
**Then** the `prompts/eval_judge.md` file hash is embedded in the score metadata, so a score is always traceable to the exact judge prompt version (FR-8.4)

**Given** the unmodified coach and the frozen golden set
**When** the judge runs for the first time
**Then** that run is recorded as the baseline (the judge's first scoring of the current coach, before any prompt edits)

**Given** a coach prompt change followed by a re-run on the same golden set with the same frozen judge model and prompt hash
**When** the two runs are compared
**Then** the score delta is computed and is attributable to the prompt change, not traffic drift — the judge model and prompt hash are identical across both runs
