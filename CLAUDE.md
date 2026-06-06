# CLAUDE.md

Project instructions for **FitAgent**.

Keep changes simple, surgical, and milestone-based. Do not overbuild.

---

## Project

FitAgent is a Telegram-based AI fitness and nutrition coach built with:

* Python
* LangGraph
* Gemini
* Supabase
* Telegram Bot API

The source of truth is:

```text
docs/handoff/fitagent-langgraph-handoff.md
schemas.py
workers/meal_logger.py
prompts/meal_logger.md
db/progress_logs.sql
```

Read these before architecture or milestone work.

---

## Coding Behavior

* State assumptions before non-trivial changes.
* Prefer the smallest safe implementation.
* Do not add features beyond the current milestone.
* Do not refactor unrelated code.
* Match existing style.
* If unsure about a library/API, use Context7.
* Run relevant tests after changes.
* Summarize changed files, verification, and anything untested.

---

## Architecture Rules

FitAgent uses **one LangGraph `StateGraph`**.

Flow:

```text
Telegram input
→ load_state
→ normalize_input
→ triage
→ classifier only if needed
→ routing gate
→ exactly one worker
→ reply
→ Telegram output
```

Rules:

* Use `chat_id` as user identity.
* Use `chat_id` as LangGraph `thread_id`.
* Every user-data query/update must be scoped by `chat_id`.
* Triage should skip classifier for onboarding, parked flows, and commands.
* Routing gate order:

  1. parked flow
  2. subscription gate
  3. profile/onboarding gate
  4. red_flag / out_of_scope
  5. normal intent route
* Every branch must reach a valid node or `END`.

---

## Worker Pattern

`meal_logger.py` is the template for other workers.

Each worker should generally have:

```text
workers/<name>.py
prompts/<name>.md
typed schema in schemas.py
tests
```

Worker rule:

```text
LLM decides → code executes
```

The LLM may return structured decisions.

The LLM must not:

* write to Supabase
* do arithmetic totals
* invent DB IDs
* return free-form decisions when a schema exists

Code must handle:

* DB reads/writes
* macro/calorie totals
* target calculations
* reply formatting where deterministic
* `chat_id` isolation

Use Pydantic + `with_structured_output(...)` for decision objects.

---

## MVP Boundaries

Do not build unless explicitly requested:

* login/auth
* payment gateway
* subscription tiers
* Redis
* admin dashboard
* WhatsApp
* wearables
* Hindi support
* RAG corpus/retriever
* complex multi-agent supervisor

Manual subscription only:

* ₹3,000/month
* 7-day trial
* operator manually updates paid status

---

## Prompts, Settings, Secrets

* All prompts live in `prompts/*.md`.
* Do not hardcode long prompts in Python.
* Centralize config in `settings.py`.
* Secrets must come from env vars:

  * `SUPABASE_URL`
  * `SUPABASE_KEY`
  * `GROQ_API_KEY`
  * `GROQ_BASE_URL`
  * `TELEGRAM_BOT_TOKEN`
  * `TELEGRAM_WEBHOOK_SECRET`
* Do not commit `.env`.

---

## Health and Safety

FitAgent is not a doctor.

* General health/fitness questions can be answered educationally.
* Red flags must route to safety handler, not coach.
* Red flags include chest pain, faintness, self-harm, disordered eating, and extreme rapid weight-loss requests.
* Out-of-scope questions should be redirected back to fitness/nutrition.

---

## Build Milestones

Build in this order:

1. **Skeleton** — graph, settings, Telegram echo, basic tests.
2. **Meal logger vertical slice** — `load_state → normalize_input → triage → meal_logger → END`.
3. **Onboarding + gates** — clients table, trial, subscription gate, profile gate.
4. **Classifier + workers** — weight logger, workout logger, coach, red_flag, out_of_scope.
5. **Cron** — check-in, weekly summary, re-engagement.
6. **Memory** — memory_writer and learned preferences.

Do not skip ahead unless explicitly asked.

---

## Before Finishing

Check:

* Did this stay within the current milestone?
* Did I avoid non-MVP features?
* Did I preserve `chat_id` isolation?
* Did LLM decisions stay structured?
* Did code handle DB writes and arithmetic?
* Did tests run?

Final response after coding:

```text
Summary:
Changed files:
Verification:
Untested / not done:
```
