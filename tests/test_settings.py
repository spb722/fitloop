import settings


def test_required_env_vars_present():
    assert settings.SUPABASE_URL
    assert settings.SUPABASE_KEY
    assert settings.TELEGRAM_BOT_TOKEN


def test_model_constants_are_strings():
    assert isinstance(settings.MODEL_FAST, str) and settings.MODEL_FAST
    assert isinstance(settings.MODEL_STRONG, str) and settings.MODEL_STRONG


def test_groq_and_db_settings_present():
    assert hasattr(settings, 'GROQ_API_KEY')
    assert hasattr(settings, 'GROQ_BASE_URL')
    assert hasattr(settings, 'DATABASE_URL')
    assert hasattr(settings, 'MAX_CONTEXT_MESSAGES')
    assert settings.MAX_CONTEXT_MESSAGES > 0
