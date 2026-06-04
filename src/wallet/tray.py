import asyncio
import os
from pathlib import Path
from threading import Thread
from typing import Awaitable, Callable

from PIL import Image
from pystray import Icon, Menu, MenuItem

from wallet.infra.log import get_logger
from wallet.infra.paths import AppPaths

logger = get_logger("tray")

BotRunner = Callable[[], Awaitable[None]]
ShutdownHook = Callable[[], Awaitable[None]]


class Tray:
    def __init__(
        self,
        paths: AppPaths,
        bot_runner: BotRunner,
        on_shutdown: ShutdownHook | None = None,
        title: str = "Wallet Bot",
    ):
        self.paths = paths
        self.bot_runner = bot_runner
        self.on_shutdown = on_shutdown
        self.loop: asyncio.AbstractEventLoop | None = None

        icon_img = Image.open(paths.icon_path).convert("RGBA")
        self.icon = Icon(
            "wallet-bot",
            icon_img,
            title,
            menu=Menu(
                MenuItem("Bot: Running", None, enabled=False),
                MenuItem("Open logs", self._open_logs),
                MenuItem("Open data folder", self._open_data_folder),
                Menu.SEPARATOR,
                MenuItem("Exit", self._exit),
            ),
        )

        self.bot_thread = Thread(target=self._run_bot, daemon=True, name="BotWorker")

    def _run_bot(self) -> None:
        try:
            self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.loop)
            self.loop.run_until_complete(self.bot_runner())
        except Exception:
            logger.exception("bot worker crashed")
            self.icon.stop()
        finally:
            if self.loop is not None:
                try:
                    self.loop.close()
                except Exception:
                    pass

    def _open_logs(self, icon: Icon, item: MenuItem) -> None:
        log_file = self.paths.logs_dir / "wallet.log"
        self._open_path(log_file)

    def _open_data_folder(self, icon: Icon, item: MenuItem) -> None:
        self._open_path(self.paths.data_dir)

    @staticmethod
    def _open_path(p: Path) -> None:
        try:
            if not p.exists():
                logger.warning("path does not exist yet: %s", p)
                return
            os.startfile(str(p))
        except Exception:
            logger.exception("failed to open %s", p)

    def _exit(self, icon: Icon, item: MenuItem) -> None:
        logger.info("exit requested from tray")
        if self.on_shutdown is not None and self.loop is not None:
            try:
                fut = asyncio.run_coroutine_threadsafe(self.on_shutdown(), self.loop)
                fut.result(timeout=5)
            except Exception:
                logger.exception("shutdown hook failed")
        icon.stop()

    def run(self) -> None:
        self.bot_thread.start()
        self.icon.run()
