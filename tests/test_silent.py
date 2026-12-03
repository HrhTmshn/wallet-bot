import asyncio
import sqlite3

from aiogram.methods import AnswerCallbackQuery, SendMessage

from wallet.storage import chat_repo
from wallet.storage.db import migrations_dir, run_migrations
from wallet.telegram.middlewares.silent import SilentSessionMiddleware


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    run_migrations(c, migrations_dir())
    return c


def _active_chat(conn, tg_id: int, *, silent: bool):
    ch = chat_repo.create_pending(conn, tg_id, "private", "T")
    chat_repo.set_status(conn, tg_id, "active")  # set_status keys on telegram_chat_id
    if silent:
        chat_repo.set_silent(conn, ch.id, True)
    return ch


async def _passthrough(bot, method):
    return method


def _run(mw, method):
    return asyncio.run(mw(_passthrough, None, method))


def test_migrations_reach_v11():
    conn = _conn()
    version = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
    assert version >= 11


def test_silent_defaults_false_and_persists():
    conn = _conn()
    ch = _active_chat(conn, 100, silent=False)
    assert chat_repo.get_by_tg_id(conn, 100).silent is False
    chat_repo.set_silent(conn, ch.id, True)
    assert chat_repo.get_by_tg_id(conn, 100).silent is True
    chat_repo.set_silent(conn, ch.id, False)
    assert chat_repo.get_by_tg_id(conn, 100).silent is False


def test_middleware_mutes_silent_chat():
    conn = _conn()
    _active_chat(conn, 200, silent=True)
    mw = SilentSessionMiddleware(conn)
    out = _run(mw, SendMessage(chat_id=200, text="x"))
    assert out.disable_notification is True


def test_middleware_keeps_sound_for_non_silent_chat():
    conn = _conn()
    _active_chat(conn, 201, silent=False)
    mw = SilentSessionMiddleware(conn)
    out = _run(mw, SendMessage(chat_id=201, text="x"))
    assert out.disable_notification is False


def test_middleware_unknown_chat_keeps_sound():
    conn = _conn()
    mw = SilentSessionMiddleware(conn)
    out = _run(mw, SendMessage(chat_id=999999, text="x"))
    assert out.disable_notification is False


def test_middleware_does_not_override_explicit_false():
    # A proactive message in a silent chat: an explicit False is not overwritten.
    conn = _conn()
    _active_chat(conn, 202, silent=True)
    mw = SilentSessionMiddleware(conn)
    out = _run(mw, SendMessage(chat_id=202, text="x", disable_notification=False))
    assert out.disable_notification is False


def test_middleware_ignores_methods_without_field():
    conn = _conn()
    mw = SilentSessionMiddleware(conn)
    out = _run(mw, AnswerCallbackQuery(callback_query_id="cq1"))
    assert getattr(out, "disable_notification", "MISSING") == "MISSING"
