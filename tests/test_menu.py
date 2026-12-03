import sqlite3

from wallet.storage import command_order_repo
from wallet.storage.db import migrations_dir, run_migrations
from wallet.telegram import commands, menu


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    run_migrations(c, migrations_dir())
    c.execute("INSERT INTO chats (telegram_chat_id, kind, status, created_at) "
              "VALUES (111, 'private', 'active', '2026-01-01')")
    return c


def test_effective_order_default_when_no_custom():
    c = _conn()
    chat_id = c.execute("SELECT id FROM chats").fetchone()[0]
    assert menu.effective_order(c, chat_id, is_admin=False) == commands.default_order(False)
    assert menu.effective_order(c, chat_id, is_admin=True) == commands.default_order(True)


def test_effective_order_uses_saved_custom():
    c = _conn()
    chat_id = c.execute("SELECT id FROM chats").fetchone()[0]
    command_order_repo.save_order(c, chat_id, ["help", "balance"])
    out = menu.effective_order(c, chat_id, is_admin=False)
    assert out[0] == "help"
    assert out[1] == "balance"
    # normalization fills in the missing ones up to the full set
    assert set(out) == set(commands.DEFAULT_USER_ORDER)
