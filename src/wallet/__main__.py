import sys

from wallet.config import load_config
from wallet.infra.log import get_logger, setup_logging
from wallet.infra.paths import resolve_paths
from wallet.telegram.bot import WalletBot
from wallet.tray import Tray


def main() -> int:
    paths = resolve_paths()
    paths.ensure()

    setup_logging(paths.logs_dir, console=not paths.is_frozen)
    logger = get_logger()

    try:
        cfg = load_config(paths.env_path)
    except Exception:
        logger.exception("config load failed")
        return 1

    logger.info(
        "config loaded: tz=%s currency=%s admin_id=%s frozen=%s",
        cfg.tz, cfg.currency, cfg.telegram_admin_id, paths.is_frozen,
    )

    bot = WalletBot(cfg)
    tray = Tray(paths=paths, bot_runner=bot.run, on_shutdown=bot.shutdown)

    try:
        tray.run()
    except KeyboardInterrupt:
        logger.info("keyboard interrupt")
    logger.info("exited cleanly")
    return 0


if __name__ == "__main__":
    sys.exit(main())
