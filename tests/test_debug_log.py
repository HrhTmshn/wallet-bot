import asyncio
import logging
import sys

from aiogram.methods import SendMessage
from aiogram.types import CallbackQuery, Chat, Message, Update, User

import wallet.__main__ as entry
from wallet.infra.log import RedactionFilter, get_logger, setup_logging
from wallet.telegram.middlewares.debug_trace import (
    DebugIncomingMiddleware,
    DebugOutgoingMiddleware,
)


# ---- RedactionFilter ----

def _record(msg, *args):
    return logging.LogRecord("wallet", logging.INFO, __file__, 1, msg, args, None)


def test_redaction_scrubs_secrets():
    f = RedactionFilter()
    f.add(["TOKEN123", "GROQKEY456"])
    rec = _record("calling api with %s and key %s", "TOKEN123", "GROQKEY456")
    f.filter(rec)
    out = rec.getMessage()
    assert "TOKEN123" not in out
    assert "GROQKEY456" not in out
    assert out.count("***") == 2


def test_redaction_noop_without_secrets():
    f = RedactionFilter()
    rec = _record("plain %s", "text")
    assert f.filter(rec) is True
    assert rec.getMessage() == "plain text"


def test_redaction_leaves_clean_text():
    f = RedactionFilter()
    f.add(["SECRET"])
    rec = _record("nothing sensitive here")
    f.filter(rec)
    assert rec.getMessage() == "nothing sensitive here"


# ---- _debug_enabled ----

def test_debug_enabled_argv(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["wallet", "--debug"])
    monkeypatch.delenv("WALLET_DEBUG", raising=False)
    assert entry._debug_enabled() is True


def test_debug_enabled_env(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["wallet"])
    for val in ("1", "true", "on", "YES"):
        monkeypatch.setenv("WALLET_DEBUG", val)
        assert entry._debug_enabled() is True


def test_debug_disabled_by_default(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["wallet"])
    monkeypatch.delenv("WALLET_DEBUG", raising=False)
    assert entry._debug_enabled() is False


# ---- trace middlewares ----

class _ListHandler(logging.Handler):
    def __init__(self):
        super().__init__()
        self.messages: list[str] = []

    def emit(self, record):
        self.messages.append(record.getMessage())


def _capture():
    lg = get_logger("debug")
    lg.setLevel(logging.DEBUG)
    h = _ListHandler()
    lg.addHandler(h)
    return lg, h


def _msg_update():
    chat = Chat.model_construct(id=100, type="private")
    user = User.model_construct(id=5, is_bot=False, first_name="U", username="u")
    msg = Message.model_construct(
        message_id=1, chat=chat, from_user=user,
        text="купил мясо 100", caption=None, voice=None, photo=None, document=None,
    )
    return Update.model_construct(update_id=7, message=msg, edited_message=None, callback_query=None)


def _callback_update():
    chat = Chat.model_construct(id=100, type="private")
    user = User.model_construct(id=5, is_bot=False, first_name="U", username="u")
    cqmsg = Message.model_construct(message_id=9, chat=chat)
    cq = CallbackQuery.model_construct(
        id="c1", from_user=user, data="addk:expense", message=cqmsg, chat_instance="ci"
    )
    return Update.model_construct(update_id=8, callback_query=cq, message=None, edited_message=None)


def test_incoming_logs_message_and_passes_through():
    lg, h = _capture()
    try:
        async def handler(event, data):
            return "RESULT"
        out = asyncio.run(DebugIncomingMiddleware()(handler, _msg_update(), {}))
        assert out == "RESULT"
        joined = "\n".join(h.messages)
        assert "incoming" in joined
        assert "купил мясо 100" in joined
        assert "chat=100" in joined
    finally:
        lg.removeHandler(h)


def test_incoming_logs_callback_data():
    lg, h = _capture()
    try:
        async def handler(event, data):
            return None
        asyncio.run(DebugIncomingMiddleware()(handler, _callback_update(), {}))
        joined = "\n".join(h.messages)
        assert "callback" in joined
        assert "addk:expense" in joined
    finally:
        lg.removeHandler(h)


def test_outgoing_logs_method_and_passes_through():
    lg, h = _capture()
    try:
        async def make_request(bot, method):
            return "SENT"
        method = SendMessage(chat_id=100, text="превью текст")
        out = asyncio.run(DebugOutgoingMiddleware()(make_request, None, method))
        assert out == "SENT"
        joined = "\n".join(h.messages)
        assert "outgoing SendMessage" in joined
        assert "превью текст" in joined
    finally:
        lg.removeHandler(h)


# ---- debug_file routing ----

def test_debug_file_routing(tmp_path):
    wl = logging.getLogger("wallet")
    saved_handlers = list(wl.handlers)
    saved_level = wl.level
    saved_propagate = wl.propagate
    try:
        setup_logging(tmp_path, console=False, level=logging.DEBUG, debug_file=True)
        log = get_logger()
        log.debug("dbg-XYZ")
        log.info("inf-XYZ")
        for hh in wl.handlers:
            hh.flush()
        main_log = (tmp_path / "wallet.log").read_text(encoding="utf-8")
        debug_log = (tmp_path / "wallet.debug.log").read_text(encoding="utf-8")
        assert "inf-XYZ" in main_log
        assert "dbg-XYZ" not in main_log          # main handler is INFO-only
        assert "dbg-XYZ" in debug_log
        assert "inf-XYZ" in debug_log
    finally:
        for hh in list(wl.handlers):
            wl.removeHandler(hh)
            hh.close()
        for hh in saved_handlers:
            wl.addHandler(hh)
        wl.setLevel(saved_level)
        wl.propagate = saved_propagate
