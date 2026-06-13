from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware, Bot
from aiogram.client.session.middlewares.base import (
    BaseRequestMiddleware,
    NextRequestMiddlewareType,
)
from aiogram.methods import TelegramMethod
from aiogram.methods.base import TelegramType
from aiogram.types import TelegramObject, Update

from wallet.infra.log import get_logger

logger = get_logger("debug")

_MAX = 300


def _clip(text: str | None) -> str:
    if not text:
        return ""
    text = text.replace("\n", "\\n")
    return text if len(text) <= _MAX else text[:_MAX] + "…"


class DebugIncomingMiddleware(BaseMiddleware):
    """Dev-only: log every incoming update before auth sees it. Registered only
    when --debug, so prod never pays for it."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        try:
            self._log(event)
        except Exception:
            logger.exception("debug incoming logging failed")
        return await handler(event, data)

    @staticmethod
    def _log(event: TelegramObject) -> None:
        if not isinstance(event, Update):
            logger.debug("incoming non-update=%s", type(event).__name__)
            return
        msg = event.message or event.edited_message
        if msg is not None:
            chat = msg.chat
            user = msg.from_user
            kind = "edited" if event.edited_message else "message"
            if msg.voice:
                content = f"voice dur={msg.voice.duration}s"
            elif msg.photo:
                content = "photo"
            elif msg.document:
                content = f"document name={msg.document.file_name!r} mime={msg.document.mime_type}"
            else:
                content = f"text={_clip(msg.text or msg.caption)!r}"
            logger.debug(
                "incoming id=%s %s chat=%s user=%s(@%s) %s",
                event.update_id, kind, chat.id,
                user.id if user else None, user.username if user else None,
                content,
            )
            return
        cq = event.callback_query
        if cq is not None:
            mid = cq.message.message_id if cq.message else None
            logger.debug(
                "incoming id=%s callback chat=%s user=%s(@%s) data=%r msg_id=%s",
                event.update_id,
                cq.message.chat.id if cq.message else None,
                cq.from_user.id, cq.from_user.username, cq.data, mid,
            )
            return
        logger.debug("incoming id=%s other", event.update_id)


class DebugOutgoingMiddleware(BaseRequestMiddleware):
    """Dev-only: log every outgoing Telegram API call. Registered only when
    --debug. The redaction filter scrubs any token from these lines."""

    async def __call__(
        self,
        make_request: NextRequestMiddlewareType[TelegramType],
        bot: Bot,
        method: TelegramMethod[TelegramType],
    ) -> Any:
        try:
            self._log(method)
        except Exception:
            logger.exception("debug outgoing logging failed")
        return await make_request(bot, method)

    @staticmethod
    def _log(method: TelegramMethod) -> None:
        name = method.__class__.__name__
        chat_id = getattr(method, "chat_id", None)
        text = getattr(method, "text", None) or getattr(method, "caption", None)
        markup = getattr(method, "reply_markup", None)
        buttons = None
        if markup is not None and getattr(markup, "inline_keyboard", None) is not None:
            buttons = sum(len(row) for row in markup.inline_keyboard)
        extra = ""
        if name == "AnswerCallbackQuery":
            extra = f" alert={getattr(method, 'show_alert', None)}"
        logger.debug(
            "outgoing %s chat=%s text=%r buttons=%s%s",
            name, chat_id, _clip(text), buttons, extra,
        )
