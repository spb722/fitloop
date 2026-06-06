import os

SUPABASE_URL: str = os.environ["SUPABASE_URL"]
SUPABASE_KEY: str = os.environ["SUPABASE_KEY"]
TELEGRAM_BOT_TOKEN: str = os.environ["TELEGRAM_BOT_TOKEN"]

# Groq (OpenAI-compatible)
GROQ_API_KEY: str = os.getenv("GROQ_API_KEY", "")
GROQ_BASE_URL: str = os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1")

MODEL_FAST   = "meta-llama/llama-4-scout-17b-16e-instruct"
MODEL_STRONG = "meta-llama/llama-4-scout-17b-16e-instruct"

# PostgreSQL direct connection (for persistent LangGraph checkpointing)
DATABASE_URL: str = os.getenv("DATABASE_URL", "")

MAX_CONTEXT_MESSAGES: int = int(os.getenv("MAX_CONTEXT_MESSAGES", "10"))
