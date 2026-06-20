import sqlite3

from wallet.storage import command_order_repo
from wallet.storage.db import migrations_dir, run_migrations
from wallet.telegram import commands


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    run_migrations(c, migrations_dir())
    return c


# ---------- migration & repo ----------

def test_migration_reaches_v15():
    c = _conn()
    assert c.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] >= 15
    tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "command_order" in tables


def test_repo_roundtrip_and_clear():
    c = _conn()
    c.execute("INSERT INTO chats (telegram_chat_id, kind, status, created_at) "
              "VALUES (111, 'private', 'active', '2026-01-01')")
    chat_id = c.execute("SELECT id FROM chats").fetchone()[0]
    assert command_order_repo.get_order(c, chat_id) == []
    command_order_repo.save_order(c, chat_id, ["add", "balance", "help"])
    assert command_order_repo.get_order(c, chat_id) == ["add", "balance", "help"]
    # повторное сохранение заменяет, не накапливает
    command_order_repo.save_order(c, chat_id, ["help", "add"])
    assert command_order_repo.get_order(c, chat_id) == ["help", "add"]
    command_order_repo.clear(c, chat_id)
    assert command_order_repo.get_order(c, chat_id) == []


# ---------- pure reorder logic ----------

def test_normalize_user_drops_unknown_and_fills_missing():
    out = commands.normalize(["balance", "nope", "chats", "balance", "add"], is_admin=False)
    # 'chats' (админская) и 'nope' выкинуты для не-админа
    assert out[:2] == ["balance", "add"]
    assert set(out) == set(commands.DEFAULT_USER_ORDER)
    assert len(out) == len(commands.DEFAULT_USER_ORDER)


def test_normalize_admin_includes_admin_commands():
    out = commands.normalize(["chats"], is_admin=True)
    assert out[0] == "chats"  # админскую можно поставить первой
    assert set(out) == set(commands.default_order(True))
    assert len(out) == len(commands.USER_COMMANDS) + len(commands.ADMIN_COMMANDS)


def test_move_up_down():
    order = list(commands.DEFAULT_USER_ORDER)
    i = order.index("find")
    up = commands.move_up(order, "find", is_admin=False)
    assert up.index("find") == i - 1
    down = commands.move_down(list(commands.DEFAULT_USER_ORDER), "find", is_admin=False)
    assert down.index("find") == i + 1


def test_move_up_at_top_is_noop():
    order = list(commands.DEFAULT_USER_ORDER)
    first = order[0]
    assert commands.move_up(order, first, is_admin=False)[0] == first


def test_admin_can_move_admin_command_to_top():
    order = commands.set_rank(commands.default_order(True), "chats", 1, is_admin=True)
    assert order[0] == "chats"


def test_set_rank_inserts_and_clamps():
    base = list(commands.DEFAULT_USER_ORDER)
    assert commands.set_rank(base, "help", 1, is_admin=False)[0] == "help"
    assert commands.set_rank(base, "balance", 99999, is_admin=False)[-1] == "balance"
    assert commands.set_rank(base, "balance", -300, is_admin=False)[0] == "balance"
    out = commands.set_rank(base, "balance", 3, is_admin=False)
    assert out.index("balance") == 2
    assert sorted(out) == sorted(base)


def test_menu_for_respects_order_and_admin():
    order = ["help", "balance"]
    menu = commands.menu_for(order, is_admin=False)
    assert menu[0].command == "help"
    assert menu[1].command == "balance"
    assert len(menu) == len(commands.DEFAULT_USER_ORDER)
    admin_menu = commands.menu_for(order, is_admin=True)
    assert len(admin_menu) == len(commands.DEFAULT_USER_ORDER) + len(commands.ADMIN_COMMANDS)


def test_commands_command_in_catalog():
    assert "commands" in commands.DEFAULT_USER_ORDER
