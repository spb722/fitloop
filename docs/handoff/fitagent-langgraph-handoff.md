# FitAgent — LangGraph Engineering Handoff

> **Audience:** the engineers implementing FitAgent.
> **Purpose:** a complete, gap-free build spec. Read it top to bottom once before writing code.
> **Companion code:** `meal_logger.py`, `schemas.py`, `prompts/meal_logger.md`, `db/progress_logs.sql` already exist as the reference template — every other worker is built the same way.
> **Book references:** "The Complete LangGraph Blueprint" (Karanja Maina James). Cited inline as **[Blueprint → Chapter / Section]** with the concept name so you can locate it even if your copy's page numbers differ. Read the cited section before implementing the part that references it.

---

## 1. Overview & Scope

FitAgent is an AI fitness & nutrition coach delivered entirely inside **Telegram**. There is no app to install — the user chats, sends voice notes, and sends food photos, and the agent onboards them, generates plans, logs meals/weight/workouts, answers coaching questions, runs daily check-ins, and learns their preferences over time.

This is a **re-engineering of the earlier "Hermes" agent** (which was built on a Claude-Code skills-and-markdown architecture) into an explicit **LangGraph** graph, so the flow is inspectable, controllable, and multi-user.

### In scope (MVP)
- Multi-user, **subscription-based** (single flat plan, ₹3,000/month).
- Telegram channel (text + voice + image input).
- Workers: onboarding, meal_logger, weight_logger, workout_logger, coach (un-grounded at first), check-in (cron), weekly-summary (cron), memory_writer.
- Memory: per-user profile + learned preferences.
- Guardrails: safety, scope, cost (see §15).

### Explicitly OUT of scope (do not build now)
- No login/auth (identity = Telegram chat_id; see §3).
- No payment-provider integration — payments are **manual** (UPI/payment link, operator activates).
- No subscription tiers (single plan only).
- No admin dashboard (a lightweight Supabase view suffices for now).
- No wearables, no WhatsApp, no Hindi, no RAG corpus yet — all future phases.

---

## 2. Architecture & Core Principles

### 2.1 The shape: one graph, a router, many workers
FitAgent is **one** LangGraph `StateGraph`. A message enters, a cheap **triage + classifier** decides what it is, and a **conditional edge** routes it to exactly **one worker**, which does its job and replies. This is the flat **supervisor/router pattern** — the same structure as the Blueprint's customer-support agent.

- **[Blueprint → TDD Customer-Support Agent / "Understanding the Workflow"]** — the canonical template: an `intent_classifier_node`, then conditional routing to `order_status_node`, `product_inquiry_node`, `general_chat_node`. Our router→workers design is this, renamed for fitness.
- **[Blueprint → Case Study 22.1, "Customer Support Automation: The AI Help Desk"]** — same pattern described at the solution level (nodes for intent detection, handling, escalation).

> **We are NOT using** the heavier multi-agent supervisor (**[Blueprint → Chapter 13, "Agent Supervisor" / Practical Example 2: Customer Service Automation]**) or **[Blueprint → Chapter 14, "Hierarchical Agent Teams"]**. Those wrap each worker as an autonomous `create_react_agent` and let agents talk to each other. We do not need that. Read Ch. 13–14 only to understand what we are deliberately avoiding and why.

### 2.2 Principle A — Decision vs Execution
Every worker splits into two halves:
- **Decision** (judgment) → the **LLM** decides, and returns a **structured object** (e.g. "is this a new meal or a correction?"). Never free-form.
- **Execution** (mechanical) → **plain code** acts on that decision: DB writes, arithmetic, replies.

The LLM never writes to the database and never does arithmetic. It proposes a typed decision; code is the gatekeeper that executes it. This is how we get LLM judgment without losing control.

### 2.3 Principle B — Tools are rare
A "tool" (an LLM-callable function, ReAct-style) is only used when a worker must *choose among several actions dynamically*. In MVP there is **one** real tool: the coach's knowledge-base retriever (added later). Everything else — including all Supabase writes — is plain node code, because the router already decided the job.
- **[Blueprint → ReAct / "How the Internal ReAct Agent Tool Works", `create_react_agent`]** — read this to understand what a tool-using agent is, so you understand why our workers are *not* built this way (except the future coach).

### 2.4 The five layers
1. **Channels & triggers** — Telegram webhook (reactive) + cron scheduler (proactive).
2. **Graph entry & routing** — load state → normalize input → triage gate → classify → route.
3. **Workers** — one prompt file + one node each.
4. **Context assembled into prompts** — soul + profile + learned memory (+ retrieval for coach).
5. **Supabase** — persistence & memory (tables + checkpoints + storage).

A request flows *down*; data is read on the way down (state, profile, memory) and written on the way up (logs, checkpoints, learned prefs). The cron scheduler re-enters at layer 2 and reuses the same workers.

---

## 3. Identity & Multi-User Model

- **Identity = Telegram `chat_id`.** No login, no password. The user is whoever is messaging from their Telegram chat. They never see or need their chat_id.
- **Multi-user is "free" in LangGraph:** each user is a separate **`thread_id`**, and LangGraph keeps each thread's state separate.
  - **[Blueprint → Chapter 6, §6.3 "How Short-Term Memory Works" + Ch.6 Quiz Q4]** — `thread_id` uniquely identifies a session and associates it with its memory. **Set `thread_id = chat_id`.**
- **Subscription status** is per-user (see §11). Identity (no auth) and subscription gating (yes) are different things — both are true.

---

## 4. Tech Stack & Conventions

| Concern | Choice |
|---|---|
| Language | Python |
| Orchestration | LangGraph (`StateGraph`) |
| LLM | **Google Gemini** throughout — fast model (e.g. Flash) for classifier + simple replies; stronger Gemini model for plan generation & coaching. Gemini handles **text, image, and audio** natively. |
| LLM access | via the LangChain Gemini provider (`langchain-google-genai`) so LangGraph stays provider-agnostic. Use **structured output** (`with_structured_output`) for all decision schemas. |
| Database | **Supabase** (Postgres + Storage) via `supabase-py`. |
| Short-term memory | LangGraph **checkpointer** on Supabase Postgres (see §10). |
| Long-term memory | LangGraph **store** on Supabase Postgres (see §10). |
| Cache/queue | **No Redis** — the checkpointer is our session memory. Add Redis only if a real performance wall appears. |

### Conventions
- **All prompts live in `/prompts/*.md`** — never hardcode prompt text in Python. Load at node init. (Matches SRS NFR-010.)
- **Secrets via env vars:** `SUPABASE_URL`, `SUPABASE_KEY`, `GEMINI_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`.
- **Model names are config**, not literals scattered in code (one settings module).
- Repo layout (extends the Blueprint's recommended structure in **[Blueprint → TDD Customer-Support Agent / "Project Setup / Directory Structure"]**):
```
fitagent/
├── graph.py            # builds & compiles the StateGraph
├── schemas.py          # State + all decision schemas  (EXISTS)
├── settings.py         # env vars, model names
├── entry/
│   ├── load_state.py
│   ├── normalize_input.py   # audio->text, size checks
│   ├── triage.py            # fast/slow gate + commands
│   └── classifier.py
├── routing.py          # the precondition gate (profile, subscription, parked-flow)
├── workers/
│   ├── onboarding.py
│   ├── meal_logger.py       # EXISTS — the template
│   ├── weight_logger.py
│   ├── workout_logger.py
│   ├── coach.py
│   ├── checkin.py           # cron-entered
│   ├── weekly_summary.py    # cron-entered
│   └── memory_writer.py
├── prompts/                 # every prompt as .md  (meal_logger.md EXISTS)
├── channel/
│   ├── telegram_in.py       # webhook -> State
│   └── telegram_out.py      # reply -> Telegram
├── cron/scheduler.py
└── db/                      # SQL schemas (progress_logs.sql EXISTS)
```

---

## 5. State Schema

The **State** is the shared notebook that flows through every node. Defined as a `TypedDict`.
- **[Blueprint → Chapter 1 "Step 4: Setting Up the Graph Structure" + Chapter 4 §4.1 State]** — state is a `TypedDict`; nodes receive it, return a (partial) updated dict; LangGraph merges the result.
- **[Blueprint → Chapter 6 Quiz Q6]** — confirms `TypedDict` is the state structure.
- For the `messages` list we use an **additive reducer** so appends merge instead of overwrite. **[Blueprint → Chapter 6 §6.7.1 "Reducers"]** explains reducers; and the customer-support `CustomerState` shows `messages: Annotated[Sequence[BaseMessage], operator.add]` in **[Blueprint → TDD Customer-Support Agent / Node 1 Implementation]**.

Fields (already in `schemas.py`, extended here for the full system):

| Field | Type | Set by | Read by |
|---|---|---|---|
| `chat_id` | str | telegram_in | everything (identity / thread_id) |
| `stage` | str | load_state / workers | triage, routing |
| `subscription_ok` | bool | load_state | routing (subscription gate) |
| `text` | str? | telegram_in / normalize_input (transcription) | classifier, all workers |
| `image_b64` | str? | telegram_in | meal_logger |
| `audio_b64` | str? | telegram_in | normalize_input (then cleared) |
| `intent` | str? | classifier | routing |
| `profile` | dict? | load_state | all workers, context assembly |
| `pending` | dict? | a worker parking a flow | triage (resume) |
| `reply` | str? | the worker | telegram_out |
| `messages` | list (additive) | workers | memory_writer, weekly_summary |

`stage` values: `new` (no profile) · `onboarding` (mid questions) · `active` (normal) · `awaiting_meal_confirm` (parked clarify) · extend as needed.

---

## 6. Stages & The Triage Gate (fast path / slow path)

The classifier is an LLM call (costs latency + money). The **routing function** is a plain `if` (free). So the optimization is: **only call the classifier when state can't already tell us where the message goes.**

The **triage gate** runs right after entry and reads `stage` + checks for commands, **with no LLM**:
- `stage == onboarding` → straight to `onboarding` (skip classifier).
- `stage == awaiting_meal_confirm` (or any `pending` flow) → straight back to the parked worker (skip classifier).
- message is a **command** (`/today`, `/macro`, etc.) → direct handler (skip classifier).
- otherwise (open, free-form, `active`) → **classifier** (slow path).

This means during a full onboarding the classifier fires **zero** times.

LangGraph supports choosing the first node from state via a **conditional entry point**:
- **[Blueprint → Chapter 4 §4.3.4 "Conditional Entry point"]** — selecting the entry node based on state.
- **[Blueprint → Chapter 4 §4.3.3 "Conditional Edges" + Lesson3b "choose_greeting_node"]** — the exact mechanic: a function reads state and returns the name of the next node. Our triage gate and routing function are both this.
- **[Blueprint → Lesson3b "normalize_greeting_node"]** — the precedent for a preprocessing step before branching; our `normalize_input` (audio→text) is the same idea.

---

## 7. Intent Classifier (slow path only)

A single Gemini (fast model) call that tags the message into one intent. Returns just the label.
- **[Blueprint → TDD Customer-Support Agent / Node 1: Intent Classifier]** — copy this node's shape exactly: a small `IntentEnum`, a classifier prompt, `classifier_chain.invoke(...)`, write `state["intent"]`. They use `gpt-4o-mini`; we use Gemini Flash for the identical reason (classification is a tiny job).

**Intent set:** `log_meal` · `log_weight` · `log_workout` · `coaching` · `plan_change` · `progress` · `checkin_reply` · `red_flag` · `out_of_scope`.

(`red_flag` and `out_of_scope` are guardrail intents — see §15.)

---

## 8. Routing Function & Precondition Gates

After the intent is known, a **plain-code** routing function picks the worker. Crucially it reads **intent + full state**, not intent alone — this is what prevents "log a meal before onboarding" from crashing a worker.

**Gate order (first match wins):**
1. **Parked flow?** `pending`/`awaiting_*` set → resume that worker.
2. **Subscription gate:** `subscription_ok == False` → `payment_required` handler (renewal/UPI message). *Skip coaching entirely.*
3. **Profile gate:** `profile is None` → `onboarding` (regardless of intent).
4. **Guardrail:** intent `red_flag` → safety handler; `out_of_scope` → redirect handler.
5. Else → the worker matching `intent`.

Because a brand-new user is in trial (`subscription_ok == True`), they pass gate 2 and land in onboarding via gate 3 — no conflict.

- **[Blueprint → Chapter 4 §4.3.3 Conditional Edges, "check_subscription" example]** — the book's own example is literally a premium-vs-regular branch returning the next node name. Our gate is the same function, with more branches. Implement as `add_conditional_edges("classifier", route_fn, {...})`.
- **Design rule:** *the router checks preconditions; the worker assumes they're met.* Workers never defend against missing profile/subscription — the gate already guaranteed it.

---

## 9. Worker Specs

Every worker = **one prompt file** (`/prompts/<name>.md`) + **one node function**. Each node: load context → (LLM decision if needed) → execute in code → set `reply` + new `stage`. Build each as its own node added with `add_node`, wired with edges to END (or back to a confirm step).
- **[Blueprint → Chapter 4 §4.2 Nodes / §4.3 Edges]** — node = function(state)→state; `add_node`, `add_edge`, `add_edge(node, END)`.

### 9.1 meal_logger — **THE TEMPLATE (already built)**
Handles **text and image** in one worker (Gemini is multimodal). Audio is already text by this point (normalize_input).
- **Decision schema** (`MealDecision` in `schemas.py`): `action ∈ {insert, update, clarify}`, `foods[]` (each with per-item macros), `meal_label`, `confidence`, `target_log_id`, `clarify_question`.
- **Flow:** load today's meals (the new-vs-correction context) → Gemini returns `MealDecision` → code: `clarify` parks the flow (`stage=awaiting_meal_confirm`); `update` edits `target_log_id`; `insert` adds a row → code **sums** macros (never the LLM) → reply with running daily total.
- **Structured output:** `with_structured_output(MealDecision)`. Precedent for structured decisions: **[Blueprint → Chapter 13 / Plan-and-Execute, `llm.with_structured_output(Plan)` and the `Act`/`Response` Pydantic models]**.
- **DB:** writes `progress_logs` (`log_type='meal'`). See `db/progress_logs.sql`.

> **Use this file as the pattern for every worker below.**

### 9.2 weight_logger
- Decision schema `WeightDecision`: `action ∈ {insert, update, clarify}`, `weight_kg`, `unit`, `confidence`, `target_log_id`.
- Simpler than meals (one number). Same insert/update/clarify skeleton.
- **DB:** `progress_logs` (`log_type='weight'`).

### 9.3 workout_logger
- Decision schema `WorkoutDecision`: `action ∈ {new_session, edit_set, clarify}`, `exercises[]` (name, sets, reps, weight), `session_label`, `target_log_id`.
- Same skeleton; richer payload.
- **DB:** `progress_logs` (`log_type='workout'`).

### 9.4 onboarding (multi-turn)
- Asks the SRS **FR-002** fields one at a time, conversationally: name, age, sex, weight, height, goal, training level, training days/week, equipment access, dietary preference, allergies, medical conditions.
- State carries which question is pending; each user reply advances it. Stays `stage=onboarding` until complete, then computes targets (see §12) and flips `stage=active`.
- **Resume after interruption** (e.g. 24h gap) is automatic because the checkpointer restored the in-progress state. This is exactly the cross-session recall in **[Blueprint → Chapter 6 §6.6.2 "In-Memory Persistence Across Sessions"]** — same `thread_id`, conversation resumes where it stopped.
- On completion, write the full `clients` row; trigger plan generation.

### 9.5 coach (un-grounded for MVP; RAG later)
- MVP: a Gemini call with soul + profile + learned memory + the question → answer. **No retriever yet.**
- Apply guardrail tiers here (see §15): Tier-1 educational framing in the prompt; Tier-2 red flags are caught upstream by the `red_flag` intent and never reach here.
- **Later — add RAG:** insert a `retrieve` step before the answer (the one real tool). Read **[Blueprint → Chapter 11 "Understanding the RAG Workflow in LangGraph: Retrieval AI Agent"]** for the retrieve→generate node structure, and **[Blueprint → Chapter 11 "Vector Stores in RAG Systems"]** for the store. Corrective/Adaptive variants (**[Blueprint → Chapter 12]**) are a future nicety, not MVP.

### 9.6 checkin (cron-entered) & 9.7 weekly_summary (cron-entered)
- Not triggered by a user message — the **scheduler** invokes the graph at a node (see §13).
- `checkin`: morning nudge / "how did today go?"; reads recent `progress_logs`.
- `weekly_summary`: reads the week's `progress_logs` + `messages`, summarizes, suggests adjustments. Reuses the same workers/state — no separate system.

### 9.8 memory_writer (runs after meaningful turns / on cron)
- Distills durable preferences from the conversation and updates the long-term store (see §10).
- **Decision/execution split applies:** the LLM proposes typed memory items; code writes them.

---

## 10. Memory System

Two layers, both from **[Blueprint → Chapter 6]** (read the whole chapter — it is the backbone of our memory):

### 10.1 Short-term — the checkpointer
- Saves a snapshot of state at **every super-step**, keyed by `thread_id`. Restores the conversation when the user returns.
- **[Blueprint → Chapter 6 §6.2–6.5 MemorySaver + §6.7.1 Checkpointers]** — concept, `compile(checkpointer=...)`, and the `StateSnapshot` properties (config, metadata, values, next).
- **Production storage:** **[Blueprint → Chapter 6 §6.7.4 "Key Checkpointer Libraries"]** lists `MemorySaver` (testing), `SQLiteSaver` (small prod), **`PostgresSaver` (large-scale prod)**. **Use the Postgres checkpointer pointed at Supabase.** Use `MemorySaver` only in local tests.
- Methods you'll use: `get_state`, `get_state_history` (**[Blueprint → Ch.6 Quiz Q5]** → `graph.get_state_history(config)`).

### 10.2 Long-term — the store (learned preferences)
- Survives across sessions, **namespaced per user** (use `chat_id`).
- **[Blueprint → Chapter 6 §6.6.5 / §6.7.2 InMemoryStore, `put()` / `search()`, namespace = (user_id, "memories")]** — the API. **[Blueprint → §6.7.3 "Using Checkpointers and InMemoryStore Together"]** — compile with **both**: `compile(checkpointer=..., store=...)`, and access the store inside a node via the injected `store` arg. Swap `InMemoryStore` for the Supabase-backed store in production.

### 10.3 What we store (typed, not freeform)
Memory item: `{ type, value, updated_at }`, namespaced by `chat_id`. Allowed `type` values (fixed vocabulary):
- `training_pref` — e.g. "dislikes running", "trains best mornings"
- `nutrition_pref` — e.g. "Indian vegetarian", "skips breakfast"
- `constraint` — recurring learned limits, e.g. "knee flares on heavy squats"
- `coaching_style` — e.g. "responds to tough love", "wants short replies"
- `context` — e.g. "travels often", "busy weekday evenings"

### 10.4 memory_writer rules
1. **Durable only** — "ate dal today" is a *log* (goes to `progress_logs`), not a preference.
2. **Update, don't duplicate** — check for an existing item of same type+similar value; revise it.
3. **Revisable** — preferences change; overwrite stale ones.
4. **Capped** — summarize/prune if a type grows large, so prompts stay small.

### 10.5 SOUL.md (agent personality)
- A **static** prompt fragment (NOT memory). Same voice every turn — direct, science-based, encouraging, no fluff. Loaded once and prepended to every user-facing worker.

---

## 11. Billing & Subscription (manual + 7-day trial)

Single flat plan, ₹3,000/month. **No payment-provider integration.**

**Lifecycle:**
1. First message from a new chat_id → `load_state` creates a `clients` row: `subscription_status='trial'`, `trial_ends_at = now + 7 days`. Onboarding begins. Full access during trial.
2. **Access check** (in `load_state`, written to `state.subscription_ok`): active if `now < trial_ends_at` **OR** `now < paid_until`; else expired.
3. **Subscription gate** (routing §8 gate 2): expired → `payment_required` handler sends UPI ID / payment link; coaching does not run.
4. **Payment:** user pays out-of-band via UPI → **operator** sets `paid_until = now + 30 days`, `subscription_status='active'` (a Supabase row update / tiny ops script).
5. **Renewal:** when `paid_until` lapses → expired → renewal message.

**Operator visibility:** a Supabase view listing `chat_id, name, subscription_status, trial_ends_at, paid_until`. Full dashboard is future scope.

---

## 12. Knowledge Strategy

Fitness knowledge has three flavors; each has a different home. **Do not put everything in RAG.**

| Flavor | Examples | Home | RAG? |
|---|---|---|---|
| **Math you compute** | calorie target (Mifflin-St Jeor BMR × activity), macro split, 1RM | a **formula in code** | No |
| **Facts you look up** | exercise list (muscle/equipment/substitutions), food macros | **structured Supabase tables** | No |
| **Advice you reason about** | "is creatine safe?", "why am I stuck?" | curated text corpus | **Yes — later** |

- **Calorie/macro math (needed for onboarding completion + plan generation):** implement Mifflin-St Jeor BMR, multiply by activity factor for TDEE, apply goal adjustment (deficit/surplus), then split macros (protein per body weight, fat %, remainder carbs). All in code — instant, free, correct every time.
- **exercises table:** seed ~50–100 rows (name, muscle_group, equipment, substitutions). Plan generation and substitutions are SQL filters, not semantic search.
- **RAG (future):** start small (30–50 hand-curated Q&As), authored/curated in-house (not scraped — copyright + quality). Coach is **un-grounded** until then.

---

## 13. Proactive / Cron Jobs

The graph is reactive by default. Proactive messages come from a **cron scheduler** (as in the original Hermes) that **invokes the same graph** at a chosen node, for a given `chat_id` (→ `thread_id`). No separate system; the cron path reuses workers, state, memory.

- **Daily check-in** — morning, per active user.
- **Weekly summary** — Sunday, per active user.
- **Re-engagement** — user silent N days → gentle nudge.
- The scheduler loads each active user's thread and runs the relevant cron worker. State persistence via the checkpointer means each user's context is intact (**[Blueprint → Chapter 6 §6.6]** cross-session recall).

---

## 14. Telegram Integration

**Inbound (`channel/telegram_in.py`):** webhook receives an update. Validate `TELEGRAM_WEBHOOK_SECRET`. Map to State:
- text message → `text`.
- voice note → download the audio file → `audio_b64` (transcribed to `text` in `normalize_input`).
- photo → download → `image_b64`.
- always set `chat_id`.

**`normalize_input` node:** if `audio_b64` present, Gemini transcribes → `text`, then clears audio. Guarantees every downstream node sees `text` (+ `image_b64` if a photo). This is why the classifier and workers never need to handle audio.

**Outbound (`channel/telegram_out.py`):** after the graph sets `state.reply`, send via Telegram `sendMessage` (or `sendPhoto`/`sendChatAction` as needed).

---

## 15. Guardrails (safety + scope + cost)

Guardrails live in **three places**, not one node:
(a) a shared **guardrail prompt fragment** prepended to user-facing workers; (b) two **classifier intents** (`red_flag`, `out_of_scope`) routed to dedicated handlers; (c) **entry-node code checks** for cost.

### 15.1 Safety — medical, two tiers
- **Tier 1 — general questions touching health** (most traffic): answer normally with an **educational framing** — "this is general educational information; for your specific situation, consult a doctor." (e.g. protein targets, "is creatine safe", knee-friendly exercises.)
- **Tier 2 — acute danger / disordered patterns / self-harm** (chest pain or faintness during exercise; requests for extreme/rapid weight loss; signs of disordered eating; self-harm): **do not coach through it even with a disclaimer.** The agent stops, expresses care, and points to a doctor / appropriate help. Caught by the `red_flag` intent → safety handler; never reaches the coach. This is both an ethical duty and the product's largest liability exposure.

### 15.2 Scope
- Keep the agent a fitness/nutrition coach. Off-topic asks (homework, legal/financial, general chat) → `out_of_scope` intent → cheap redirect handler. Backstopped by a scope line in the shared prompt fragment.

### 15.3 Cost (entry-node code, before any Gemini call)
- Per-user **message rate cap** (counter keyed by chat_id), with a **tighter cap for trial users** so the free week can't be abused.
- **Image/audio size & duration limits** — reject oversized uploads.
- **Max-output-token cap** per call.

### 15.4 Output sanity
- **Trust the LLM, no checks** for MVP (Gemini is reliable on macros/plans). A cheap floor/ceiling check is trivial to add later if a bad estimate ever ships.

### 15.5 Data (non-optional minimum)
- **Per-user isolation:** never let one user's data into another's context (enforced by `chat_id` scoping on every query — note the `.eq("chat_id", chat_id)` guard already in `meal_logger.py`).
- **Deletion on request:** support deleting a user's rows (DPDP duty for a paid product holding health data).

---

## 16. Error Handling & Reliability

- **LLM call failures:** retry with backoff; on repeated failure, send a friendly fallback ("I'm having trouble right now, try again in a moment") rather than crashing the turn. Precedent: the Plan-and-Execute nodes wrap steps in try/except and return an `error` field — **[Blueprint → Chapter 10 / Plan-and-Execute, the `error: Optional[str]` field and try/except in `plan_step`/`execute_step`]**.
- **Parked-flow safety:** a `clarify`/`awaiting_*` state must always be resumable; the triage gate (§6) handles resume. Don't leave a user stuck.
- **Graph hygiene:** every node must reach `END` (or a known next node). An unrouted conditional target raises `GraphRecursionError` — **[Blueprint → Chapter 4 Quiz, "no direct edge to END"]**. Map every branch.
- **Idempotency:** Telegram may redeliver a webhook; de-dupe on the update id so a meal isn't logged twice.

---

## 17. Observability & Logging

- **Structured log per interaction:** `chat_id`, detected `intent`, worker, model used, latency, token counts, decision `action`, success/error. (SRS NFR-012.)
- Use for cost tracking (per-user Gemini spend), debugging misroutes, and improving the classifier.
- **PII:** keep health data out of plain logs where avoidable; log ids/intents, not full message bodies, unless needed for debugging.
- The Blueprint repeatedly recommends adding logging in the worker "refactor" step (**[Blueprint → TDD Customer-Support Agent / Node 2 "Refactor"]**).

---

## 18. Build Sequence & Milestones

Build a **vertical slice first**, then add layers. Do not build all workers at once.

**Milestone 0 — Skeleton.** `State`, empty graph, Postgres checkpointer on Supabase, Telegram in/out echo. *Accept:* a message round-trips and is remembered next turn (verify with `get_state`). Ref: **[Blueprint → Ch.1 build/compile/invoke + Ch.6 MemorySaver]**.

**Milestone 1 — First worker loop.** `load_state → normalize_input → triage → meal_logger → END`. *Accept:* "had 2 rotis and dal" logs a row; "actually 3 rotis" updates it (not a new row); running total is correct.

**Milestone 2 — Onboarding + gates.** Add `onboarding`, the profile gate, and the subscription/trial logic. *Accept:* a brand-new user is taken through onboarding even if they try to log first; trial starts; expired user gets the payment message.

**Milestone 3 — Classifier + remaining loggers + coach.** Add the slow-path classifier, `weight_logger`, `workout_logger`, un-grounded `coach`, and guardrail intents. *Accept:* free-form messages route correctly; red_flag/out_of_scope handled.

**Milestone 4 — Proactive.** Cron scheduler → `checkin`, `weekly_summary`, re-engagement. *Accept:* a scheduled check-in fires and reads the right user's recent logs.

**Milestone 5 — Learning.** `memory_writer` + the long-term store; context assembly pulls learned prefs into prompts. *Accept:* a stated preference ("I hate running") shows up influencing a later plan/answer.

**Future (post-MVP):** RAG corpus + retriever in coach (Ch. 11/12); admin dashboard; wearables; WhatsApp; output sanity checks.

---

## 19. Quick Reference — Book Sections to Read, by Task

| You're building… | Read in the Blueprint |
|---|---|
| State / nodes / edges | Ch.1 "Setting Up the Graph"; Ch.4 §4.1–4.3 |
| The router / triage / routing | Ch.4 §4.3.3 Conditional Edges, §4.3.4 Conditional Entry point; Lesson3b |
| Classifier + worker nodes | TDD Customer-Support Agent (Nodes 1–4); Case Study 22.1 |
| Structured LLM decisions | Ch.10/13 `with_structured_output(...)` + Pydantic `Plan`/`Act` |
| Checkpointer (short-term) | Ch.6 §6.2–6.5, §6.7.1, §6.7.4 (use PostgresSaver) |
| Store (long-term prefs) | Ch.6 §6.6, §6.7.2, §6.7.3 |
| thread_id / multi-user | Ch.6 §6.3, §6.6.2, Ch.6 Quiz Q4 |
| Tools (only the future coach retriever) | ReAct §"How the Internal ReAct Agent Tool Works"; Ch.11 RAG |
| What we're NOT doing | Ch.13 Agent Supervisor; Ch.14 Hierarchical Teams |
| Error handling | Ch.10 Plan-and-Execute try/except + `error` field; Ch.4 Quiz (END) |

---

*End of handoff. The four existing files (`schemas.py`, `meal_logger.py`, `prompts/meal_logger.md`, `db/progress_logs.sql`) are the worked reference for §5, §9.1, and §12 — clone their pattern for every remaining worker.*
