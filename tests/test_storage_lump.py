import sqlite3
from datetime import datetime, timezone

import pytest

from wallet.storage import category_repo, chat_repo, transaction_repo
from wallet.storage.db import migrations_dir, run_migrations


@pytest.fixture
def conn() -> sqlite3.Connection:
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    run_migrations(c, migrations_dir())
    yield c
    c.close()


@pytest.fixture
def chat(conn) -> int:
    ch = chat_repo.create_pending(conn, 1001, "private", "Test")
    chat_repo.set_status(conn, ch.id, "active")
    return ch.id


def test_transaction_is_lump_sum_persists(conn, chat):
    food = category_repo.create(conn, chat, "Одежда", "expense")
    when = datetime(2026, 6, 10, tzinfo=timezone.utc)
    tx = transaction_repo.create(
        conn, chat_id=chat, category_id=food.id, amount=3000,
        kind="expense", source="manual", occurred_at=when, is_lump_sum=True,
    )
    fetched = transaction_repo.get_by_id(conn, tx.id)
    assert fetched is not None
    assert fetched.is_lump_sum is True


def test_transaction_is_lump_sum_defaults_to_false(conn, chat):
    food = category_repo.create(conn, chat, "Еда", "expense")
    when = datetime(2026, 6, 10, tzinfo=timezone.utc)
    tx = transaction_repo.create(
        conn, chat_id=chat, category_id=food.id, amount=100,
        kind="expense", source="manual", occurred_at=when,
    )
    fetched = transaction_repo.get_by_id(conn, tx.id)
    assert fetched is not None
    assert fetched.is_lump_sum is False


def test_sum_lump_in_period_counts_only_lump_expenses(conn, chat):
    food = category_repo.create(conn, chat, "Еда", "expense")
    clothing = category_repo.create(conn, chat, "Одежда", "expense")
    salary = category_repo.create(conn, chat, "Зарплата", "income")
    when = datetime(2026, 6, 10, tzinfo=timezone.utc)
    transaction_repo.create(conn, chat_id=chat, category_id=food.id,
                            amount=100, kind="expense", source="manual", occurred_at=when)
    transaction_repo.create(conn, chat_id=chat, category_id=clothing.id,
                            amount=3000, kind="expense", source="manual", occurred_at=when,
                            is_lump_sum=True)
    transaction_repo.create(conn, chat_id=chat, category_id=clothing.id,
                            amount=500, kind="expense", source="manual", occurred_at=when,
                            is_lump_sum=True)
    transaction_repo.create(conn, chat_id=chat, category_id=salary.id,
                            amount=22000, kind="income", source="manual", occurred_at=when)

    start = datetime(2026, 6, 1, tzinfo=timezone.utc)
    end = datetime(2026, 7, 1, tzinfo=timezone.utc)
    total = transaction_repo.sum_lump_in_period(conn, chat, start, end)
    assert total == 3500.0


def test_sum_today_non_lump_excludes_lump(conn, chat):
    food = category_repo.create(conn, chat, "Еда", "expense")
    clothing = category_repo.create(conn, chat, "Одежда", "expense")
    when = datetime(2026, 6, 10, tzinfo=timezone.utc)
    transaction_repo.create(conn, chat_id=chat, category_id=food.id,
                            amount=200, kind="expense", source="manual", occurred_at=when)
    transaction_repo.create(conn, chat_id=chat, category_id=clothing.id,
                            amount=4000, kind="expense", source="manual", occurred_at=when,
                            is_lump_sum=True)

    start = datetime(2026, 6, 10, 0, tzinfo=timezone.utc)
    end = datetime(2026, 6, 11, 0, tzinfo=timezone.utc)
    total = transaction_repo.sum_today_non_lump(conn, chat, start, end)
    assert total == 200.0
