import logging
import sys
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOGGER_NAME = "wallet"


class RedactionFilter(logging.Filter):
    """Scrubs secret literals (bot token, API keys) out of every log record
    before it reaches a handler. Belt-and-suspenders: aiogram/provider errors
    can embed the bot token in an api.telegram.org/bot<TOKEN>/ URL."""

    def __init__(self) -> None:
        super().__init__()
        self._secrets: list[str] = []

    def add(self, values: list[str]) -> None:
        for v in values:
            if v and v not in self._secrets:
                self._secrets.append(v)

    def filter(self, record: logging.LogRecord) -> bool:
        if not self._secrets:
            return True
        msg = record.getMessage()
        red = msg
        for s in self._secrets:
            red = red.replace(s, "***")
        if red != msg:
            record.msg = red
            record.args = ()
        return True


_redaction = RedactionFilter()


def install_redaction(values: list[str]) -> None:
    """Register secret values to scrub from all logs. Called once after config
    load; applies in both dev and prod."""
    _redaction.add(values)


def setup_logging(
    logs_dir: Path,
    *,
    console: bool,
    max_bytes: int = 5_242_880,
    backup_count: int = 3,
    level: int = logging.INFO,
    debug_file: bool = False,
) -> logging.Logger:
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = logs_dir / f"{LOGGER_NAME}.log"

    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(level)
    logger.propagate = False

    for h in list(logger.handlers):
        logger.removeHandler(h)
        try:
            h.close()
        except Exception:
            pass

    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] [%(threadName)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = RotatingFileHandler(
        log_path, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8"
    )
    file_handler.setLevel(logging.INFO)
    file_handler.setFormatter(formatter)
    file_handler.addFilter(_redaction)
    logger.addHandler(file_handler)

    if debug_file:
        debug_path = logs_dir / f"{LOGGER_NAME}.debug.log"
        debug_handler = RotatingFileHandler(
            debug_path, maxBytes=max_bytes, backupCount=backup_count, encoding="utf-8"
        )
        debug_handler.setLevel(logging.DEBUG)
        debug_handler.setFormatter(formatter)
        debug_handler.addFilter(_redaction)
        logger.addHandler(debug_handler)

    if console and sys.stdout is not None:
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass
        stream = logging.StreamHandler(stream=sys.stdout)
        stream.setFormatter(formatter)
        stream.addFilter(_redaction)
        logger.addHandler(stream)

    logger.info(
        "--- session started %s UTC ---", datetime.now(timezone.utc).isoformat(timespec="seconds")
    )
    return logger


def get_logger(suffix: str | None = None) -> logging.Logger:
    if suffix:
        return logging.getLogger(f"{LOGGER_NAME}.{suffix}")
    return logging.getLogger(LOGGER_NAME)
