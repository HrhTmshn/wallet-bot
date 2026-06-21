import asyncio
import sqlite3

from aiogram import Bot, Dispatcher
from aiogram.types import BotCommandScopeDefault

from wallet.ai.interfaces import (
    AdviceGenerator,
    IntentExtractor,
    ReceiptParser,
    SearchFilterExtractor,
    TranscriptionProvider,
)
from wallet.config import Config
from wallet.infra.log import get_logger
from wallet.telegram.middlewares.auth import AuthMiddleware
from wallet.telegram.middlewares.debug_trace import (
    DebugIncomingMiddleware,
    DebugOutgoingMiddleware,
)
from wallet.telegram.middlewares.silent import SilentSessionMiddleware
from wallet.telegram import menu
from wallet.telegram.scheduler import ReportScheduler
from wallet.storage import chat_repo
from wallet.telegram.routers import admin as admin_router
from wallet.telegram.routers import auth as auth_router
from wallet.telegram.routers import categories as categories_router
from wallet.telegram.routers import command_order as command_order_router
from wallet.telegram.routers import common as common_router
from wallet.telegram.routers import find as find_router
from wallet.telegram.routers import reports as reports_router
from wallet.telegram.routers import settings as settings_router
from wallet.telegram.routers import text as text_router
from wallet.telegram.routers import transactions as transactions_router
from wallet.telegram.routers import tx_edit as tx_edit_router

logger = get_logger("telegram")


class WalletBot:
    def __init__(
        self,
        cfg: Config,
        conn: sqlite3.Connection,
        extractor: IntentExtractor,
        transcriber: TranscriptionProvider,
        receipt_parser: ReceiptParser,
        advice_generator: AdviceGenerator,
        search_extractor: SearchFilterExtractor,
        debug: bool = False,
    ):
        self.cfg = cfg
        self.conn = conn
        self.extractor = extractor
        self.transcriber = transcriber
        self.receipt_parser = receipt_parser
        self.advice_generator = advice_generator
        self.search_extractor = search_extractor
        self.bot = Bot(token=cfg.telegram_bot_token)
        if debug:
            self.bot.session.middleware(DebugOutgoingMiddleware())
        self.bot.session.middleware(SilentSessionMiddleware(conn))
        self.dp = Dispatcher()
        if debug:
            # Registered before AuthMiddleware so it sees every update,
            # including ones auth blocks (pending/blocked chats).
            self.dp.update.outer_middleware(DebugIncomingMiddleware())
        self.dp.update.outer_middleware(AuthMiddleware(conn, cfg.telegram_admin_id))
        self.dp.include_router(admin_router.build_router(cfg.telegram_admin_id))
        self.dp.include_router(auth_router.router)
        self.dp.include_router(transactions_router.router)
        self.dp.include_router(tx_edit_router.router)
        self.dp.include_router(reports_router.router)
        self.dp.include_router(find_router.router)
        self.dp.include_router(categories_router.router)
        self.dp.include_router(settings_router.router)
        self.dp.include_router(command_order_router.router)
        self.dp.include_router(text_router.router)
        self.dp.include_router(common_router.router)
        self.scheduler = ReportScheduler(self.bot, conn, advice_generator)
        self._polling_task: asyncio.Task | None = None

    async def run(self) -> None:
        try:
            me = await self.bot.get_me()
            logger.info("logged in as @%s id=%s", me.username, me.id)
        except Exception:
            logger.exception("get_me failed (check TELEGRAM_BOT_TOKEN)")
            raise
        await self._publish_commands()
        logger.info("start polling")
        self._polling_task = asyncio.create_task(
            self.dp.start_polling(
                self.bot,
                handle_signals=False,
                conn=self.conn,
                extractor=self.extractor,
                transcriber=self.transcriber,
                receipt_parser=self.receipt_parser,
                advice_generator=self.advice_generator,
                search_extractor=self.search_extractor,
                admin_id=self.cfg.telegram_admin_id,
            )
        )
        self.scheduler.start()
        try:
            await self._polling_task
        except asyncio.CancelledError:
            logger.info("polling cancelled")

    async def _publish_commands(self) -> None:
        # Slash-menu hints are gated behind approval: no global default menu,
        # only per-chat menus for already-approved chats. Failure must not
        # block the bot from running.
        admin_id = self.cfg.telegram_admin_id
        try:
            # Clear any previously-set global default menu (pre-approval leak).
            await self.bot.delete_my_commands(scope=BotCommandScopeDefault())
            for chat in chat_repo.list_by_status(self.conn, "active"):
                await menu.publish_for_chat(self.bot, self.conn, chat, admin_id)
            logger.info("command menus published (per active chat)")
        except Exception:
            logger.exception("publishing command menus failed")

    async def shutdown(self) -> None:
        logger.info("shutdown requested")
        await self.scheduler.stop()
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
