---
title: 'FitAgent — Agent Harness Upgrade'
status: final
created: '2026-06-28'
updated: '2026-06-28'
---

# FitAgent — Agent Harness Upgrade PRD

**Owner:** Sachinpb (solo build)
**Created:** 2026-06-28
**Companion docs:** `docs/handoff/fitagent-langgraph-handoff.md` · `fitagent-harness-upgrade.html` (visual reference only — not the code contract)
**Scope:** Upgrading the existing FitAgent MVP into a full agent harness with durable memory, controlled loops, observability, and an LLMOps feedback cycle. Does **not** re-specify the MVP.

---

## 1. Background & Context

FitAgent is a Telegram-based AI fitness & nutrition coach built on a single LangGraph `StateGraph`. A message enters, a fast triage gate routes it (skipping the LLM classifier when state already determines the destination), and exactly one worker handles it under the **"LLM decides → code executes"** rule: the model returns a typed Pydantic decision, and plain Python does all DB writes, arithmetic, and reply formatting.

The MVP (milestones M0–M5) is complete and functional: 11 workers, onboarding state machine, subscription/trial gating, cron-driven proactive messages, and a basic learned-preference memory writer.

The *Anatomy of an Agent Harness* framing defines an agent as **Model + Harness**, where the harness supplies everything the model cannot do alone: durable state, tool execution, feedback loops, and constraints. FitAgent has a strong harness skeleton but four material gaps. This upgrade closes them.

### 1.1 Reality vs. Documentation

Two divergences exist between project docs and actual code — requirements target **code as it is**:

1. **LLM provider.** The handoff doc, README, and CLAUDE.md all specify Google Gemini. The actual implementation uses **Groq** (Llama 4 Scout) via `langchain_openai.ChatOpenAI` pointed at Groq's OpenAI-compatible endpoint. `settings.py` currently hardcodes both `MODEL_FAST` and `MODEL_STRONG` to the same Scout model. Setting `MODEL_STRONG` to a genuinely stronger model is a prerequisite for Phase 5 eval (see §4.8, FR-8.0).

2. **Playbook file references.** The HTML playbook cites file paths and signatures that don't match the code. Context trimming is `trim_context_node` in `graph.py` using `MAX_CONTEXT_MESSAGES=10`. `meal_logger` is a single structured-output call, not a ReAct loop. All requirements use real repository paths.

---

## 2. Goals & Non-Goals

### 2.1 Goals

- **G1 — Durability.** No user-facing state is lost on process restart or deploy. Mid-conversation flows, learned preferences, and conversation history all survive.
- **G2 — Memory that grows.** The coach retrieves the *relevant* preferences and past events for the current message rather than dumping a flat list.
- **G3 — Controlled, observable loops.** Worker execution has explicit bounds and recovery paths; no flow can get stuck indefinitely; voice input is supported.
- **G4 — Measurable quality.** Every run is traced; key workflows are scored against a frozen golden eval set; the team can answer "is the coach helping?" and "is the classifier routing correctly?" with data.

### 2.2 Non-Goals

- No multi-agent supervisor or hierarchical agent teams — FitAgent stays a flat router→workers graph.
- No payment-provider integration, subscription tiers, auth, admin dashboard, WhatsApp, wearables, or Hindi support.
- No general RAG knowledge corpus for fitness facts — per-user memory only; curated fitness-facts corpus is future scope.
- No change to the core "LLM decides → code executes" principle or `chat_id` isolation rule.

---

## 3. Gap Analysis

| Harness concept | Current state | Target state | Phase |
|---|---|---|---|
| Persistent checkpointing | `MemorySaver` (Postgres scaffold present in `graph.py` but import path wrong; falls back to RAM) | `AsyncPostgresSaver` on Supabase Postgres; survives restarts | 1 |
| Voice input | `normalize_input` clears `audio_b64`, drops voice notes | Whisper transcription → `text` | 2 |
| Observability | Python `logging` only | LangFuse structured traces (nodes, tokens, latency) | 2 |
| Semantic memory | `InMemoryStore`, flat key-per-type, RAM, lost on restart | `user_memories` pgvector table, retrieval by similarity | 3 |
| Loop guardrails | Implicit; parked flows never time out | Explicit recursion cap; 24h pending timeout | 3 |
| Memory consolidation | `memory_writer` runs only on keyword preference signals | Also runs after coaching/progress/checkin turns; saves episodes | 3–4 |
| Episodic memory | None — 10-turn window via `MAX_CONTEXT_MESSAGES` only | `episodic_memory` pgvector table; coach recalls past events | 4 |
| Eval / quality scoring | None | LLM-as-judge + deterministic checks scored against frozen golden set; results in LangFuse | 5 |

---

## 4. Functional Requirements

Requirements are tagged `FR-N.n`. Subsections 4.1–4.8 correspond to feature groups; FR numbers are contiguous in document order.

### 4.1 Phase 1 — Persistent Checkpointing

**FR-1.1** Replace the `MemorySaver` fallback in `graph.py` with a working `AsyncPostgresSaver` (package `langgraph-checkpoint-postgres`, import from `langgraph.checkpoint.postgres.aio`) pointed at `settings.DATABASE_URL`.

**FR-1.2** Call the checkpointer's one-time `setup()` (table creation) idempotently on startup.

**FR-1.3** When `DATABASE_URL` is unset (local/dev), fall back to `MemorySaver` with a `WARNING`-level log — preserve current dev ergonomics.

**FR-1.4** Keep `thread_id` equal to `chat_id`. Cron invocation in `cron/scheduler.py` already passes `configurable.thread_id = chat_id`; verify it resolves to persisted state after the async migration.

**FR-1.5** Invoke the graph with `graph.ainvoke(...)` (async), since worker nodes call Groq I/O. Wrap it with `asyncio.run(...)` in `channel/telegram_in.py`'s sync polling handler if not already async.

[ASSUMPTION: `AsyncPostgresSaver` is constructed once at startup and held for the process lifetime — it must not be used as a per-request context manager (`async with`) in a long-running process. See §10, OQ-6.]

**Touched files:** `graph.py`, `channel/telegram_in.py`, `cron/scheduler.py` (verify), `settings.py`

**Acceptance:**
- A mid-onboarding user (`stage=onboarding`) or parked confirm flow (`stage=awaiting_meal_confirm`) resumes correctly after a full process restart.
- `graph.get_state(config)` returns the prior snapshot for an existing `chat_id` after restart.
- Tests in `tests/test_graph*.py` pass.

---

### 4.2 Phase 2a — Voice Input (Whisper)

**FR-2.1** In `entry/normalize_input.py`, when `audio_b64` is present and `text` is empty, transcribe the audio with Groq's Whisper endpoint, set `state["text"]` to the transcription, and clear `audio_b64`.

**FR-2.2** Use `whisper-large-v3-turbo` via the `groq` Python client (or `openai` client pointed at Groq's `openai/v1/audio/transcriptions` endpoint). Reuses `GROQ_API_KEY` — no new key needed.

**FR-2.3** On transcription failure, set `text` to empty string and log the error at `WARNING` level. Do not raise; the turn proceeds as an empty-text message and routes via the existing echo/redirect path.

**FR-2.4** Downstream nodes (classifier, all workers) need no changes — they read `state["text"]` unchanged.

**Touched files:** `entry/normalize_input.py`

**Acceptance:**
- A Telegram voice note saying "log my breakfast, two eggs and toast" produces a logged meal entry.
- A corrupt or empty audio payload produces a `WARNING` log and the turn completes as an empty-text message without raising.

---

### 4.3 Phase 2b — LangFuse Tracing

**FR-3.1** Add to `settings.py`: `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_HOST` (default `https://cloud.langfuse.com`), and `ENABLE_TRACING = bool(LANGFUSE_PUBLIC_KEY)`.

**FR-3.2** New `utils/tracing.py` exposes `make_langfuse_handler(chat_id: str, run_id: str)`, returning a `CallbackHandler` (from `langfuse.langchain`) when tracing is enabled, or `None` otherwise. Set `session_id=chat_id`, `user_id=chat_id`, and `run_id` as a tag.

**FR-3.3** In `channel/telegram_in.py`, attach the handler per invocation via `config={"callbacks": [handler], "configurable": {"thread_id": chat_id}}`. Also attach it in `cron/scheduler.py` so proactive runs are traced.

**FR-3.4** Tracing is a strict no-op (zero overhead, zero errors) when `LANGFUSE_PUBLIC_KEY` is unset.

**FR-3.5** Update `.env.example` with all new keys.

**Touched files:** `utils/tracing.py` (new), `channel/telegram_in.py`, `cron/scheduler.py`, `settings.py`, `.env.example`

**Acceptance:**
- With keys set, each Telegram message produces one LangFuse trace showing the node tree, per-node latency, and token counts, grouped by `chat_id` in the session view.
- With keys unset, behavior is identical to current.

---

### 4.4 Phase 3a — Semantic Memory (pgvector)

**FR-4.1** New migration `db/user_memories.sql` creating table `user_memories`: `id` (uuid PK), `chat_id` (text, not null), `mem_type` (text), `value` (text), `embedding` (vector(N) — N matches `settings.EMBED_DIM`), `created_at` (timestamptz, default now()). Index on `(chat_id, mem_type)`. Requires Supabase `pgvector` extension enabled.

**FR-4.2** New `db/memory_store.py` with:
- `embed(text: str) -> list[float]` — calls the configured embedding endpoint.
- `save_memory(sb, chat_id, mem_type, value)` — upserts by deleting the prior row at `(chat_id, mem_type)`, then inserting with a fresh embedding. Preserves the one-per-type merge semantics from `MemoryItem`.
- `retrieve_relevant_memories(sb, chat_id, query, top_k=5) -> list[dict]` — calls Supabase RPC `match_user_memories(query_embedding, p_chat_id, match_count)` with cosine similarity. Returns `[{mem_type, value, similarity}]`.

**FR-4.3** **Embedding provider:** choose one OpenAI-compatible endpoint and pin in `settings.py` as `EMBED_MODEL`, `EMBED_DIM`, and `EMBED_BASE_URL`. Two supported options:
- **Cloud:** OpenAI `text-embedding-3-small` at 1536-dim (or 512-dim via `dimensions` param), via `OPENAI_API_KEY`.
- **Local/dev:** Ollama `nomic-embed-text` at 768-dim, via `OLLAMA_BASE_URL`. Zero cost; requires Ollama running locally.

  The SQL migration's `VECTOR(N)` must match `EMBED_DIM`. Changing provider after first write requires re-embedding all rows. Add `EMBED_MODEL`, `EMBED_DIM`, `EMBED_BASE_URL` to `.env.example`.

**FR-4.4** In `workers/memory_writer.py`, replace `store.put(...)` (InMemoryStore) with `save_memory(...)` (Supabase pgvector).

**FR-4.5** In `workers/coach.py`, replace `store.search(...)` with `retrieve_relevant_memories(...)` for the current message, and inject only the top-k results into the prompt.

**FR-4.6** The `MemoryItem` type vocabulary in `schemas.py` (`training_pref`, `nutrition_pref`, `constraint`, `coaching_style`, `context`) maps directly to the `mem_type` column. No schema change.

**Touched files:** `db/user_memories.sql` (new), `db/memory_store.py` (new), `workers/memory_writer.py`, `workers/coach.py`, `settings.py`, `.env.example`

**Acceptance:**
- A stated preference ("I hate running") persists across a restart and appears in a later coaching reply.
- A user with many saved preferences receives only the top-k most relevant in the coach prompt (verifiable via LangFuse trace).
- The `match_user_memories` RPC enforces `p_chat_id` as a mandatory filter; no cross-user rows are returned.

---

### 4.5 Phase 3b — Loop Guardrails

**FR-5.1 — Recursion cap.** Set an explicit `recursion_limit` (e.g. 25) on each graph invocation in `channel/telegram_in.py` and `cron/scheduler.py`. Log the stop reason at `WARNING` level when the limit is hit. This is the correct guardrail for this architecture: the loggers are single structured-output calls, not ReAct loops, so a per-agent `max_iterations` does not apply.

**FR-5.2 — Pending timeout.** In `entry/triage.py`, when routing a parked stage (`awaiting_*`), check `state.get("pending", {}).get("created_at")`. If the timestamp is more than `PENDING_TIMEOUT_HOURS` (default 24, defined in `settings.py`) in the past, route to a new `clear_pending` node. The `clear_pending` node resets `stage` to `active`, clears `pending`, and returns: "I've cleared your earlier draft — feel free to start again." Workers that park a flow must include `"created_at": datetime.now(timezone.utc).isoformat()` in the `pending` payload when setting `stage=awaiting_*`.

**FR-5.3 — Status feedback (optional).** For operations with expected latency >2s (e.g. Whisper transcription in `normalize_input`, image analysis in `meal_logger`), send a Telegram `typing` chat action before the slow call. Implement only after Phase 3 timing data confirms which operations consistently exceed the threshold. Send a chat action, not a text message — a chat action avoids double-messaging.

**Touched files:** `channel/telegram_in.py`, `cron/scheduler.py`, `entry/triage.py`, `graph.py` (new `clear_pending` node + edge), `workers/meal_logger.py`, `workers/weight_logger.py`, `workers/workout_logger.py` (add `created_at` to parked payload), `settings.py`

**Acceptance:**
- A user who triggers a `clarify` parked flow and never replies has it auto-cleared when their next message arrives more than 24h later; the message routes normally.
- A deliberately pathological input does not drive the graph past the recursion limit; the stop is logged at `WARNING`.

---

### 4.6 Phase 3–4 — Memory Consolidation Routing

**FR-6.1** Keep the existing keyword fast-path in `_should_run_memory_writer` (`graph.py`) for the loggers.

**FR-6.2** Also route to `memory_writer` when `intent` ∈ {`coaching`, `progress`, `checkin_reply`}. Verify the existing static `coach → memory_writer` edge aligns with this so episodes are saved on those turns.

**FR-6.3** `memory_writer` must return `{}` and must never overwrite the prior worker's `reply`.

**Touched files:** `graph.py`

**Acceptance:**
- A coaching turn with no keyword signal triggers preference extraction and episode save (after Phase 4 is live).
- A one-off log entry ("ate dal today") does **not** produce a spurious preference entry.

---

### 4.7 Phase 4 — Episodic Memory (pgvector)

**FR-7.1** New migration `db/episodic_memory.sql` creating table `episodic_memory`: `id` (uuid PK), `chat_id` (text), `summary` (text), `key_topics` (text[]), `embedding` (vector(N) — same dimension as `user_memories`), `created_at` (timestamptz). Index on `chat_id`.

**FR-7.2** New `db/episodic_store.py` with:
- `save_episode(sb, chat_id, summary, key_topics)` — embeds `summary` and inserts a row.
- `retrieve_relevant_episodes(sb, chat_id, query, top_k=3) -> list[dict]` — calls Supabase RPC `match_episodic_memory(query_embedding, p_chat_id, match_count)`.

**FR-7.3** `workers/memory_writer.py` saves an episode after coaching-class turns (`intent` ∈ {`coaching`, `progress`, `checkin_reply`}). [ASSUMPTION: episode summary is a heuristic — truncate/join the user message and coach reply to ≤300 characters — rather than a dedicated LLM summarizer call. Upgrade to `prompts/episode_summarizer.md` LLM call if summary quality is poor.]

**FR-7.4** In `workers/coach.py`, retrieve relevant episodes and include them in the system prompt so the coach can reference past events ("given your shoulder issue last month…").

**Touched files:** `db/episodic_memory.sql` (new), `db/episodic_store.py` (new), `workers/memory_writer.py`, `workers/coach.py`

**Acceptance:**
- After a user mentions an injury, a coaching message on a related topic surfaces that episode in the coach's context (verifiable via LangFuse trace).
- Episode retrieval is scoped to `chat_id` via the mandatory `p_chat_id` RPC parameter.
- [ASSUMPTION: no per-user episode cap for MVP. Revisit at scale.]

---

### 4.8 Phase 5 — Eval & Quality Scoring

#### MODEL_STRONG prerequisite

**FR-8.0** Before Phase 5 work begins, set `MODEL_STRONG` in `settings.py` to a model genuinely stronger than `MODEL_FAST` (currently Scout). Using the same model for judge and coach introduces self-preference bias. Recommended: a larger Groq-hosted model available at Phase 5 time (e.g. Llama 4 Maverick or equivalent). Document the choice in `settings.py` comments.

#### Golden eval set

**FR-8.1** Curate a frozen golden eval set of 30–50 representative coach interactions from Phase 2 LangFuse traces, covering at minimum: vague questions, progress questions, and plan-change requests. Store as a pytest fixture at `tests/fixtures/golden_coach_set.json`. Each entry: `id`, `user_message`, `profile_snapshot`, `expected_themes` (qualitative labels).

**FR-8.2** Freeze the set before the first baseline run. Inputs must not change between baseline and post-tuning runs so score deltas are attributable to the prompt change, not traffic drift. Phase 2 LangFuse traces may be retrospectively scored as a sanity check, but the golden set is the headline metric.

#### Eval functions

**FR-8.3** New `utils/eval.py` with async eval functions (no-ops when `ENABLE_TRACING` is false):
- `eval_coach_reply(trace_id, user_message, coach_reply)` — LLM-as-judge using `MODEL_STRONG`, scores relevance + specificity on a 1–5 scale, flags scores ≤2 for review, and posts the score to LangFuse.
- `eval_classifier_route(trace_id, user_message, routed_to, expected_to)` — deterministic check; logs misroutes as a LangFuse score of 0.
- Onboarding completeness check: asserts all required profile fields are populated before targets are computed.

**FR-8.4** The judge prompt lives in `prompts/eval_judge.md`. Freeze the judge model (`MODEL_STRONG`) and judge prompt across a baseline→tuning comparison pair — changing either mid-comparison measures judge drift, not coach improvement. Embed the judge prompt file hash in the LangFuse score metadata.

**FR-8.5** Run eval tasks **out-of-band** (fire-and-forget async) — they must never add latency to the user reply.

**Touched files:** `utils/eval.py` (new), `prompts/eval_judge.md` (new), `tests/fixtures/golden_coach_set.json` (new), `workers/coach.py`, `settings.py`

**Acceptance:**
- Golden set coach replies show relevance/specificity scores in LangFuse.
- After one week of Phase 5 data, classifier routing accuracy, coach quality distribution, and per-worker latency/token cost are visible in LangFuse — enough to drive a concrete `prompts/*.md` change.
- A re-run against the same golden set after a prompt change produces a comparable score delta (same `MODEL_STRONG`, same `prompts/eval_judge.md` hash).

---

## 5. Non-Functional Requirements

- **NFR-1 — `chat_id` isolation.** Scope every new query (pgvector RPCs, all new tables) by `chat_id`. Supabase RPCs must accept and enforce a `p_chat_id` parameter. Add a cross-user isolation test per new table.
- **NFR-2 — Backward compatibility.** Each phase ships independently without breaking others. A phase with missing env vars (no `DATABASE_URL`, no `LANGFUSE_PUBLIC_KEY`, no `EMBED_BASE_URL`) degrades to current behavior and never raises.
- **NFR-3 — Latency.** No upgrade may add perceptible latency to the synchronous user reply. Tracing is async; eval is out-of-band; write embeddings happen in `memory_writer` (post-reply). Retrieval embeddings are the only hot-path calls and must be top-k bounded.
- **NFR-4 — Cost control.** Use `MODEL_STRONG` only for eval (out-of-band), never in the live reply path. Embedding calls are metered; the Ollama local option is available for zero-cost development.
- **NFR-5 — Secrets via env only.** Put new keys (`LANGFUSE_*`, `OPENAI_API_KEY` or `OLLAMA_BASE_URL`, `EMBED_MODEL`, `EMBED_DIM`) in `.env` / `settings.py`, never hardcoded. Update `.env.example`.
- **NFR-6 — Prompts in `/prompts`.** Any new prompt (eval judge, episode summarizer if upgraded) lives in `prompts/*.md`, not inline in Python.
- **NFR-7 — Data deletion.** Cover new per-user tables (`user_memories`, `episodic_memory`) with on-request user-data deletion (`chat_id`-scoped delete of all rows).

---

## 6. Phased Rollout

Each phase is independently shippable. Recommended order by impact-to-effort:

| Phase | Deliverable | New files | Changed files | Est. effort |
|---|---|---|---|---|
| **1** | Persistent checkpointing | — | `graph.py`, `channel/telegram_in.py`, `settings.py` | ~1h |
| **2** | Whisper + LangFuse tracing | `utils/tracing.py` | `entry/normalize_input.py`, `channel/telegram_in.py`, `cron/scheduler.py`, `settings.py`, `.env.example` | ~2–3h |
| **3** | Semantic memory + loop guardrails | `db/memory_store.py`, `db/user_memories.sql` | `workers/memory_writer.py`, `workers/coach.py`, `entry/triage.py`, `graph.py`, logger workers (×3) | ~5–7h |
| **4** | Episodic memory | `db/episodic_store.py`, `db/episodic_memory.sql` | `workers/memory_writer.py`, `workers/coach.py` | ~3–4h |
| **5** | Eval + feedback loop | `utils/eval.py`, `prompts/eval_judge.md`, `tests/fixtures/golden_coach_set.json` | `workers/coach.py`, `settings.py` | ~4–5h |

> Phase 3 bundles loop guardrails with semantic memory because they touch overlapping files; split if smaller PRs are preferred. Phase 5 depends on Phase 2 (LangFuse traces must exist before curation).

---

## 7. Dependencies & Prerequisites

| Dependency | Blocks |
|---|---|
| `langgraph-checkpoint-postgres` installed; `DATABASE_URL` set and reachable | Phase 1 |
| `channel/telegram_in.py` supports async graph invocation (`asyncio.run` or native async) | Phase 1 |
| Groq `audio/transcriptions` endpoint (confirmed: Whisper v3 turbo supported) | Phase 2 |
| LangFuse account (free tier) + keys set | Phase 2, Phase 5 |
| Supabase `pgvector` extension enabled | Phase 3, Phase 4 |
| Embedding provider chosen; `EMBED_DIM` pinned; `db/user_memories.sql` migration applied | Phase 3 |
| Phase 3 deployed (same embedding dimension); `db/episodic_memory.sql` migration applied | Phase 4 |
| Phase 2 live (LangFuse traces available for golden set curation) | Phase 5 |
| `MODEL_STRONG` set to a model genuinely stronger than `MODEL_FAST` | Phase 5 |

> Note: the original PRD listed 6 prerequisites; two were expanded for precision (embedding pin separated from pgvector; Phase 3 prerequisite for Phase 4 made explicit). These additions are load-bearing, not padding.

---

## 8. Risks & Mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| Postgres checkpointer migration loses in-flight RAM state | One-time reset of parked flows for active users | Deploy during low traffic; in-flight RAM state is already lost on every restart today, so net risk is limited to the deploy window |
| `AsyncPostgresSaver` connection pool exhaustion under Telegram polling | Dropped messages or timeout errors | Configure pool size in `settings.py`; use `psycopg[pool]`; monitor connection count in LangFuse |
| Single-process assumption broken by horizontal scaling | Two processes handling the same `chat_id` concurrently, corrupting graph state | FitAgent runs single-process at current scale; document this constraint; revisit before any multi-instance deploy |
| Embedding on the hot path adds latency to coach replies | Slower responses | Retrieval is top-k bounded; write embeddings post-reply in `memory_writer` |
| Embedding provider change mid-flight invalidates stored vectors | Silent quality regression (mismatched dimensions or semantic space) | Pin `EMBED_DIM` in `settings.py`; if provider changes, re-embed all rows via a migration script |
| pgvector RPC missing `chat_id` filter | Cross-user data leak (severe) | Mandatory `p_chat_id` param in every RPC; add a cross-user isolation test per new table |
| LLM judge has self-preference bias | Misleading eval scores | `MODEL_STRONG` (judge) must differ from `MODEL_FAST` (coach); pair with deterministic checks |
| Golden set becomes stale as product evolves | Scores diverge from real user experience | Re-curate at major product milestones; preserve old set for longitudinal comparison |
| HTML playbook code copied verbatim | Build errors (wrong file paths / signatures) | Use this PRD's real-path requirements as source of truth |

---

## 9. Success Metrics

| Metric | Method | Target |
|---|---|---|
| Durability | Parked/onboarding flows surviving restarts | 0 lost sessions across deploys (was: all lost on restart) |
| Personalisation | LLM judge (`MODEL_STRONG`) scores the frozen golden set against the **unmodified coach** — this first run, taken immediately before any prompt edits, is the baseline. After tuning, the same frozen set and the same frozen judge re-run. Score delta is attributable to the prompt change, not traffic drift. | Measurable lift — Δ ≥ 0.3 on 1–5 scale |
| Routing accuracy | Deterministic classifier check on weekly 50-message hand-labelled sample | ≥ 95% |
| Loop health | LangFuse step-depth distribution | < 5% of simple log intents exceed expected depth; 0 permanently stuck flows |
| Observability coverage | LangFuse trace presence | 100% of Telegram + cron runs traced when tracing is enabled |

**Counter-metrics:** Embedding retrieval must not degrade median reply time by more than 200ms. Out-of-band eval tasks must not trigger Telegram API rate-limit errors.

**Eval baseline methodology:** Curate 30–50 coach interactions from Phase 2 LangFuse traces. Freeze inputs and the judge configuration (model + prompt hash). Run the current coach against them and record scores — this is the baseline, and it is the judge's first run on the unmodified coach, captured right before any prompt tuning begins. Commit `tests/fixtures/golden_coach_set.json` and the baseline score output together in the same commit so a future re-run is provably using the same fixture. After a prompt change, re-run the same inputs with the same frozen judge. The score delta reflects prompt improvement, not traffic drift.

---

## 10. Open Questions

| # | Question | Status |
|---|----------|--------|
| OQ-1 | Embedding provider and dimension | Resolved: choose OpenAI `text-embedding-3-small` (1536-dim or 512 reduced) for cloud, or Ollama `nomic-embed-text` (768-dim) for local. Pin `EMBED_DIM` before Phase 3 migration. |
| OQ-2 | `AsyncPostgresSaver` vs `PostgresSaver` | Resolved: `AsyncPostgresSaver` — worker nodes call Groq async I/O; graph must run with `ainvoke`. |
| OQ-3 | `MODEL_STRONG` upgrade | Resolved as requirement (FR-8.0): must differ from `MODEL_FAST` before Phase 5. Specific model chosen at Phase 5 time. |
| OQ-4 | Episode summarization: heuristic vs. LLM | [ASSUMPTION FR-7.3]: heuristic first (truncate/join to ≤300 chars). Upgrade if quality is poor. |
| OQ-5 | Episodic memory retention policy | [ASSUMPTION FR-7.4]: no per-user cap for MVP. Revisit at scale. |
| OQ-6 | `AsyncPostgresSaver` connection lifecycle | [ASSUMPTION FR-1.5]: constructed once at startup, held for process lifetime. Not used as a per-request context manager. Verify against `langgraph-checkpoint-postgres` docs at implementation time. |
