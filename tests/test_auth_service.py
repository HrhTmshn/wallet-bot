from datetime import datetime

from aiogram.types import User as TgUser

from wallet.domain.models import Chat
from wallet.services.auth_service import access_request_text


def _chat(title):
    return Chat(
        id=1, telegram_chat_id=-100, kind="group", title=title, status="pending",
        currency="UAH", timezone="Europe/Kyiv", created_at=datetime(2026, 1, 1), approved_at=None,
    )


def test_request_text_escapes_title_and_name():
    user = TgUser(id=5, is_bot=False, first_name="Tom <3", last_name="& Jerry")
    text = access_request_text(_chat("Я & жена <budget>"), user)
    assert "Я &amp; жена &lt;budget&gt;" in text
    assert "Tom &lt;3 &amp; Jerry" in text
    assert "<code>-100</code>" in text
