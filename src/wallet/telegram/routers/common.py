from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from wallet.infra.log import get_logger

logger = get_logger("router.common")

router = Router(name="common")


@router.message(Command("start"))
async def _start(message: Message) -> None:
    await message.answer("Wallet Bot online. Currently in echo mode.")
    user_id = message.from_user.id if message.from_user else None
    logger.info("/start chat_id=%s user_id=%s", message.chat.id, user_id)


@router.message()
async def _echo(message: Message) -> None:
    text = message.text or "<non-text message>"
    await message.answer(f"echo: {text}")
    logger.info("echo chat_id=%s text=%r", message.chat.id, text[:80])
