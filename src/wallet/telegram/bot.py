import asyncio

from aiogram import Bot, Dispatcher
from aiogram.filters import Command
from aiogram.types import Message

from wallet.config import Config
from wallet.infra.log import get_logger

logger = get_logger("telegram")


class WalletBot:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.bot = Bot(token=cfg.telegram_bot_token)
        self.dp = Dispatcher()
        self._polling_task: asyncio.Task | None = None
        self._register_handlers()

    def _register_handlers(self) -> None:
        dp = self.dp

        @dp.message(Command("start"))
        async def _start(message: Message) -> None:
            await message.answer("Wallet Bot online. Currently in echo mode.")
            user_id = message.from_user.id if message.from_user else None
            logger.info("/start chat_id=%s user_id=%s", message.chat.id, user_id)

        @dp.message()
        async def _echo(message: Message) -> None:
            text = message.text or "<non-text message>"
            await message.answer(f"echo: {text}")
            logger.info("echo chat_id=%s text=%r", message.chat.id, text[:80])

    async def run(self) -> None:
        try:
            me = await self.bot.get_me()
            logger.info("logged in as @%s id=%s", me.username, me.id)
        except Exception:
            logger.exception("get_me failed (check TELEGRAM_BOT_TOKEN)")
            raise
        logger.info("start polling")
        self._polling_task = asyncio.create_task(
            self.dp.start_polling(self.bot, handle_signals=False)
        )
        try:
            await self._polling_task
        except asyncio.CancelledError:
            logger.info("polling cancelled")

    async def shutdown(self) -> None:
        logger.info("shutdown requested")
        if self._polling_task is not None and not self._polling_task.done():
            self._polling_task.cancel()
            try:
                await self._polling_task
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.exception("polling task raised during cancellation")
        try:
            await self.bot.session.close()
        except Exception:
            logger.exception("session close failed")
        logger.info("shutdown complete")
