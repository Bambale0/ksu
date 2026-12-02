"""Regression for destinations in a confirmed Telegram browser-login message."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.types import Chat, Message, User

from app.bot.handlers import browser_approval


@pytest.mark.asyncio
@pytest.mark.parametrize("purpose", ["studio", "payments"])
async def test_confirmed_browser_login_offers_studio_and_topup(monkeypatch, purpose):
    monkeypatch.setattr(browser_approval.settings, "public_base_url", "https://roxy.example/")
    transition = AsyncMock(return_value=["approved", purpose])
    monkeypatch.setattr(browser_approval.approval, "transition", transition)
    edit_text = AsyncMock()
    monkeypatch.setattr(Message, "edit_text", edit_text)
    user = User(id=123, is_bot=False, first_name="QA")
    callback = SimpleNamespace(
        message=Message(
            message_id=1,
            date=datetime.now(timezone.utc),
            chat=Chat(id=user.id, type="private"),
        ),
        from_user=user,
        data="wa:y:test-ticket",
        answer=AsyncMock(),
    )

    await browser_approval.decide_browser_approval(callback, AsyncMock())

    transition.assert_awaited_once()
    callback.answer.assert_awaited_once_with("Вход подтверждён")
    edit_text.assert_awaited_once()
    text = edit_text.await_args.args[0]
    assert "исходную вкладку" in text
    assert "потребуется новый вход" in text
    buttons = [
        button
        for row in edit_text.await_args.kwargs["reply_markup"].inline_keyboard
        for button in row
    ]
    expected = [
        ("Открыть веб-версию", "https://roxy.example/mini-app/"),
        ("Пополнить ROX", "https://roxy.example/mini-app/payments/"),
    ]
    if purpose == "payments":
        expected.reverse()
    assert [(button.text, button.url) for button in buttons] == expected
    assert all(button.callback_data is None for button in buttons)
