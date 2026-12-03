import html

from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.types import User as TgUser

from wallet.domain.models import Chat
from wallet.infra.log import get_logger

logger = get_logger("services.auth")


def _display_name(tg_user: TgUser) -> str:
    if tg_user.username:
        return f"@{tg_user.username}"
    name = " ".join(p for p in (tg_user.first_name, tg_user.last_name) if p)
    return name or f"id:{tg_user.id}"


def access_request_text(chat: Chat, tg_user: TgUser | None) -> str:
    lines = [
        "New chat is requesting access.",
        "",
        f"Type: {chat.kind}",
        f"Chat ID: <code>{chat.telegram_chat_id}</code>",
    ]
    if chat.title:
        lines.append(f"Title: {html.escape(chat.title)}")
    if tg_user is not None:
        name = html.escape(_display_name(tg_user))
        lines.append(f"Requested by: {name} (user_id=<code>{tg_user.id}</code>)")
    return "\n".join(lines)


def access_request_keyboard(chat_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🟢 Принять", callback_data=f"auth:approve:{chat_id}"
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🟡 Отклонить", callback_data=f"auth:decline:{chat_id}"
                ),
                InlineKeyboardButton(
                    text="🔴 Заблокировать", callback_data=f"auth:block:{chat_id}"
                ),
            ],
        ]
    )


async def dm_admin_request(
    bot: Bot, admin_id: int, chat: Chat, tg_user: TgUser | None
) -> None:
    text = access_request_text(chat, tg_user)
    kb = access_request_keyboard(chat.telegram_chat_id)
    try:
        await bot.send_message(
            admin_id, text, reply_markup=kb, parse_mode="HTML",
            disable_notification=False,
        )
    except Exception:
        logger.exception("failed to DM admin about chat %s", chat.telegram_chat_id)
