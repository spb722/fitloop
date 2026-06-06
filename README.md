# FitAgent

Telegram-based AI fitness and nutrition coach built with LangGraph, Gemini, and Supabase.

## Setup

```bash
pip install langgraph langchain-openai supabase "python-telegram-bot>=22.0" httpx pytest
cp .env.example .env
# fill in .env with real values
```

## Environment variables

| Variable | Description |
|---|---|
| `SUPABASE_URL` | Supabase project URL |
| `SUPABASE_KEY` | Supabase anon or service-role key |
| `GROQ_API_KEY` | Groq API key (LLM provider) |
| `GROQ_BASE_URL` | Groq base URL (default: https://api.groq.com/openai/v1) |
| `TELEGRAM_BOT_TOKEN` | Telegram bot token from @BotFather |

## Database setup

Run both SQL files against your Supabase project:

```bash
# In Supabase SQL editor or via psql:
-- db/clients.sql
-- db/progress_logs.sql
```

## Run locally

```bash
python -c "from channel.telegram_in import run; run()"
```

Uses polling — no webhook, no public URL, no secret required.

## Tests

```bash
pytest
```

## Architecture

```
Telegram → channel/telegram_in.py
         → graph.py (StateGraph)
             load_state → normalize_input → triage → echo_stub → reply_formatter
         → channel/telegram_out.py → Telegram
```

See `docs/handoff/fitagent-langgraph-handoff.md` for the full build spec.
