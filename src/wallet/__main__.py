import ctypes
import logging
import os
import sys
from pathlib import Path

from wallet.ai import gemini_provider, groq_provider, receipt_provider, whisper_provider
from wallet.ai.gemini_provider import (
    GeminiAdviceGenerator,
    GeminiIntentExtractor,
    GeminiSearchFilterExtractor,
)
from wallet.ai.groq_provider import (
    GroqAdviceGenerator,
    GroqIntentExtractor,
    GroqSearchFilterExtractor,
)
from wallet.ai.health import DownAlerts, Watched
from wallet.ai.receipt_provider import GeminiReceiptParser
from wallet.ai.router import (
    FallbackAdviceGenerator,
    FallbackIntentExtractor,
    FallbackSearchFilterExtractor,
)
from wallet.ai.whisper_provider import GroqWhisperTranscriber
from wallet.config import load_config
from wallet.infra import secrets, single_instance
from wallet.infra.log import get_logger, install_redaction, setup_logging
from wallet.infra.paths import resolve_paths
from wallet.storage import (
    category_repo,
    chat_repo,
    pending_repo,
    pending_tx_edits_repo,
    search_repo,
    seed,
)
from wallet.storage.db import connect, run_migrations
from wallet.telegram.bot import WalletBot
from wallet.tray import Tray


def main() -> int:
    if len(sys.argv) >= 2 and sys.argv[1] == "--encrypt-env":
        return _cli_encrypt_env(sys.argv[2:])

    paths = resolve_paths()
    paths.ensure()

    if not single_instance.acquire("WalletBotSingleInstance"):
        return 1

    debug = _debug_enabled()
    setup_logging(
        paths.logs_dir,
        console=not paths.is_frozen,
        level=logging.DEBUG if debug else logging.INFO,
        debug_file=debug,
    )
    logger = get_logger()
    if debug:
        logger.info("debug logging enabled -> logs/wallet.debug.log")

    try:
        cfg = load_config(paths.env_path)
    except Exception:
        logger.exception("config load failed")
        return 1

    install_redaction(
        [cfg.telegram_bot_token, cfg.groq_api_key, cfg.google_ai_studio_api_key]
    )

    logger.info(
        "config loaded: tz=%s currency=%s admin_id=%s frozen=%s",
        cfg.tz, cfg.currency, cfg.telegram_admin_id, paths.is_frozen,
    )

    db_path = paths.data_dir / "wallet.db"
    conn = connect(db_path)
    try:
        schema_version = run_migrations(conn)
        logger.info("db ready at %s, schema_version=%s", db_path, schema_version)
        _backfill_seed_categories(conn)
        purged = pending_repo.delete_older_than(conn, hours=24)
        if purged:
            logger.info("purged %d stale pending extractions", purged)
        purged_edits = pending_tx_edits_repo.cleanup_stale(conn, hours=24)
        if purged_edits:
            logger.info("purged %d stale pending tx edits", purged_edits)
        purged_sessions = search_repo.cleanup_sessions(conn, hours=24)
        purged_searches = search_repo.cleanup_pending(conn, hours=24)
        if purged_sessions or purged_searches:
            logger.info(
                "purged %d stale search sessions, %d pending searches",
                purged_sessions, purged_searches,
            )

        alerts = DownAlerts(cfg.tz)
        groq_text = f"GROQ · {groq_provider.DEFAULT_MODEL}"
        gemini_text = f"Gemini · {gemini_provider.DEFAULT_MODEL}"

        def watch(provider, service):
            return Watched(provider, service, alerts)

        groq_key, gemini_key = cfg.groq_api_key, cfg.google_ai_studio_api_key
        extractor = FallbackIntentExtractor(
            primary=watch(GroqIntentExtractor(api_key=groq_key), groq_text),
            fallback=watch(GeminiIntentExtractor(api_key=gemini_key), gemini_text),
        )
        transcriber = watch(
            GroqWhisperTranscriber(api_key=groq_key), f"GROQ · {whisper_provider.DEFAULT_MODEL}"
        )
        receipt_parser = watch(
            GeminiReceiptParser(api_key=gemini_key), f"Gemini (чеки) · {receipt_provider.DEFAULT_MODEL}"
        )
        advice_generator = FallbackAdviceGenerator(
            primary=watch(GroqAdviceGenerator(api_key=groq_key), groq_text),
            fallback=watch(GeminiAdviceGenerator(api_key=gemini_key), gemini_text),
        )
        search_extractor = FallbackSearchFilterExtractor(
            primary=watch(GroqSearchFilterExtractor(api_key=groq_key), groq_text),
            fallback=watch(GeminiSearchFilterExtractor(api_key=gemini_key), gemini_text),
        )

        bot = WalletBot(
            cfg, conn, extractor, transcriber, receipt_parser, advice_generator,
            search_extractor, debug=debug,
        )
        alerts.bind(lambda text: bot.bot.send_message(cfg.telegram_admin_id, text))
        tray = Tray(paths=paths, bot_runner=bot.run, on_shutdown=bot.shutdown)

        try:
            tray.run()
        except KeyboardInterrupt:
            logger.info("keyboard interrupt")
    finally:
        conn.close()

    logger.info("exited cleanly")
    return 0


def _debug_enabled() -> bool:
    if "--debug" in sys.argv:
        return True
    return os.environ.get("WALLET_DEBUG", "").strip().lower() in ("1", "true", "yes", "on")


def _backfill_seed_categories(conn) -> None:
    logger = get_logger()
    for chat in chat_repo.list_by_status(conn, "active"):
        # Only seed chats that have no categories at all (legacy/healing).
        # A chat that deleted some defaults owns its list — don't resurrect them.
        if category_repo.list_for_chat(conn, chat.id, include_archived=True):
            continue
        inserted = seed.seed_categories_for_chat(conn, chat.id)
        if inserted:
            logger.info(
                "seeded %d categories for category-less chat tg_chat_id=%s",
                inserted, chat.telegram_chat_id,
            )


def _cli_encrypt_env(args: list[str]) -> int:
    paths = resolve_paths()
    if args:
        env_path = Path(args[0]).resolve()
    else:
        env_path = paths.env_path
    out_path = env_path.parent / (env_path.name + ".dpapi")

    if not env_path.exists():
        _show_message(
            "Wallet — encrypt-env",
            f"Файл не найден:\n{env_path}\n\n"
            f"Положи plaintext .env рядом с wallet.exe и запусти снова.",
            error=True,
        )
        return 1

    try:
        plaintext = env_path.read_bytes()
        ciphertext = secrets.encrypt(plaintext)
        out_path.write_bytes(ciphertext)
    except Exception as e:
        _show_message(
            "Wallet — encrypt-env",
            f"Ошибка при шифровании:\n{e}",
            error=True,
        )
        return 1

    _show_message(
        "Wallet — encrypt-env",
        f"Готово.\n\n"
        f"Зашифрованный файл:\n{out_path}\n\n"
        f"Теперь удали plaintext {env_path.name} и запусти wallet.exe как обычно.\n\n"
        f"ВАЖНО: blob привязан к текущему Windows-пользователю и этой машине. "
        f"Если переименуешь аккаунт, сменишь машину или скопируешь файл другому юзеру — "
        f"бот не расшифрует и попросит сделать --encrypt-env заново.",
    )
    return 0


def _show_message(title: str, text: str, *, error: bool = False) -> None:
    MB_ICONWARNING = 0x30
    MB_ICONINFO = 0x40
    flags = MB_ICONWARNING if error else MB_ICONINFO
    ctypes.windll.user32.MessageBoxW(None, text, title, flags)


if __name__ == "__main__":
    sys.exit(main())
