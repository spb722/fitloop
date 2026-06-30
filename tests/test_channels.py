import pytest
from unittest.mock import AsyncMock, MagicMock, patch


def _make_text_update(chat_id: int, text: str):
    update = MagicMock()
    update.message.chat_id = chat_id
    update.message.text = text
    update.message.voice = None
    update.message.photo = None
    return update


@pytest.mark.asyncio
async def test_handle_text_routes_to_graph():
    update = _make_text_update(123, "hi")
    context = MagicMock()
    context.bot.send_message = AsyncMock()
    # No persistent graph wired (dev) → _handle_message falls back to the
    # module-level graph. bot_data is a real dict in production.
    context.application.bot_data = {}

    with patch("channel.telegram_in.graph") as mock_graph:
        mock_graph.ainvoke = AsyncMock(return_value={"reply": "[echo] hi"})
        from channel.telegram_in import _handle_message
        await _handle_message(update, context)

    context.bot.send_message.assert_called_once_with(chat_id="123", text="[echo] hi")


@pytest.mark.asyncio
async def test_handle_no_message_skips_graph():
    update = MagicMock()
    update.message = None
    context = MagicMock()
    context.bot.send_message = AsyncMock()

    with patch("channel.telegram_in.graph") as mock_graph:
        mock_graph.ainvoke = AsyncMock()
        from channel.telegram_in import _handle_message
        await _handle_message(update, context)

    mock_graph.ainvoke.assert_not_called()
    context.bot.send_message.assert_not_called()
