import sqlite3

import pytest

from wallet.__main__ import _backfill_seed_categories
from wallet.storage import category_repo, chat_repo, seed, transaction_repo
from wallet.storage.db import migrations_dir, run_migrations


@pytest.fixture
def conn() -> sqlite3.Connection:
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = ON")
    run_migrations(c, migrations_dir())
    yield c
    c.close()


def _active_chat(conn: sqlite3.Connection, tg_id: int = 5001):
    ch = chat_repo.create_pending(conn, tg_id, "private", "Test")
    chat_repo.set_status(conn, tg_id, "active")
    return ch


def test_delete_empty_category(conn: sqlite3.Connection) -> None:
    ch = _active_chat(conn)
    cat = category_repo.create(conn, ch.id, "Хобби", "expense")
    category_repo.delete(conn, cat.id)
    assert category_repo.get_by_id(conn, cat.id) is None


def test_delete_nonempty_category_blocked_by_fk(conn: sqlite3.Connection) -> None:
    ch = _active_chat(conn)
    cat = category_repo.create(conn, ch.id, "Еда", "expense")
    transaction_repo.create(
        conn, chat_id=ch.id, category_id=cat.id, amount=100,
        kind="expense", source="manual",
    )
    with pytest.raises(sqlite3.IntegrityError):
        category_repo.delete(conn, cat.id)
    assert category_repo.get_by_id(conn, cat.id) is not None


def test_list_with_counts(conn: sqlite3.Connection) -> None:
    ch = _active_chat(conn)
    food = category_repo.create(conn, ch.id, "Еда", "expense")
    category_repo.create(conn, ch.id, "Аренда", "expense")
    transaction_repo.create(
        conn, chat_id=ch.id, category_id=food.id, amount=50,
        kind="expense", source="manual",
    )
    transaction_repo.create(
        conn, chat_id=ch.id, category_id=food.id, amount=70,
        kind="expense", source="manual",
    )
    counts = {cat.name: n for cat, n in category_repo.list_with_counts(conn, ch.id)}
    assert counts == {"Еда": 2, "Аренда": 0}


def test_rename_keeps_transactions(conn: sqlite3.Connection) -> None:
    ch = _active_chat(conn)
    cat = category_repo.create(conn, ch.id, "ЖКХ", "expense")
    transaction_repo.create(
        conn, chat_id=ch.id, category_id=cat.id, amount=300,
        kind="expense", source="manual",
    )
    category_repo.rename(conn, cat.id, "Коммуналка")
    renamed = category_repo.get_by_id(conn, cat.id)
    assert renamed.name == "Коммуналка"
    counts = {c.name: n for c, n in category_repo.list_with_counts(conn, ch.id)}
    assert counts["Коммуналка"] == 1


def test_rename_to_existing_name_raises(conn: sqlite3.Connection) -> None:
    ch = _active_chat(conn)
    category_repo.create(conn, ch.id, "Еда", "expense")
    other = category_repo.create(conn, ch.id, "Транспорт", "expense")
    with pytest.raises(sqlite3.IntegrityError):
        category_repo.rename(conn, other.id, "Еда")


def test_backfill_skips_chat_with_categories(conn: sqlite3.Connection) -> None:
    ch = _active_chat(conn)
    seed.seed_categories_for_chat(conn, ch.id)
    # User deletes an empty default; it must not come back on next startup.
    zhkh = category_repo.get_by_name(conn, ch.id, "ЖКХ")
    category_repo.delete(conn, zhkh.id)
    _backfill_seed_categories(conn)
    assert category_repo.get_by_name(conn, ch.id, "ЖКХ") is None


def test_backfill_seeds_empty_chat(conn: sqlite3.Connection) -> None:
    ch = _active_chat(conn)
    assert category_repo.list_for_chat(conn, ch.id) == []
    _backfill_seed_categories(conn)
    assert len(category_repo.list_for_chat(conn, ch.id)) == len(seed.DEFAULT_CATEGORIES)
