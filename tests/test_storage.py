import sqlite3
from datetime import timedelta

import pytest

from wallet.infra.clock import now_utc
from wallet.storage import category_repo, chat_repo, seed, transaction_repo, user_repo
from wallet.storage.db import migrations_dir, run_migrations


@pytest.fixture
def conn() -> sqlite3.Connection:
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = ON")
    run_migrations(c, migrations_dir())
    yield c
    c.close()


def test_migrations_apply_once(conn: sqlite3.Connection) -> None:
    version = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
    expected = sum(1 for p in migrations_dir().glob("*.sql") if p.name[:3].isdigit())
    assert version == expected


def test_migrations_idempotent_on_second_run(conn: sqlite3.Connection) -> None:
    before = conn.execute("SELECT COUNT(*) FROM schema_version").fetchone()[0]
    final = run_migrations(conn, migrations_dir())
    after = conn.execute("SELECT COUNT(*) FROM schema_version").fetchone()[0]
    assert after == before
    assert final == before


def test_user_upsert_inserts_new(conn: sqlite3.Connection) -> None:
    u = user_repo.upsert(conn, 42, "alice", "Alice", None)
    assert u.telegram_user_id == 42
    assert u.username == "alice"
    assert u.first_name == "Alice"
    assert u.last_name is None


def test_user_upsert_updates_existing_keeps_first_seen(conn: sqlite3.Connection) -> None:
    u1 = user_repo.upsert(conn, 42, "alice", "Alice", None)
    u2 = user_repo.upsert(conn, 42, "alice_renamed", "Alice", "Smith")
    assert u2.username == "alice_renamed"
    assert u2.last_name == "Smith"
    assert u2.first_seen_at == u1.first_seen_at


def test_delete_by_tg_id_cascades(conn: sqlite3.Connection) -> None:
    ch = chat_repo.create_pending(conn, 9001, "private", "Test")
    chat_repo.set_status(conn, 9001, "active")
    cat = category_repo.create(conn, ch.id, "Еда", "expense")
    transaction_repo.create(
        conn, chat_id=ch.id, category_id=cat.id, amount=100,
        kind="expense", source="manual",
    )
    deleted = chat_repo.delete_by_tg_id(conn, 9001)
    assert deleted is True
    assert chat_repo.get_by_tg_id(conn, 9001) is None
    assert category_repo.list_for_chat(conn, ch.id, include_archived=True) == []
    rows = conn.execute(
        "SELECT COUNT(*) FROM transactions WHERE chat_id = ?", (ch.id,)
    ).fetchone()
    assert rows[0] == 0


def test_delete_by_tg_id_missing_returns_false(conn: sqlite3.Connection) -> None:
    assert chat_repo.delete_by_tg_id(conn, 99999) is False


def test_chat_create_pending(conn: sqlite3.Connection) -> None:
    chat = chat_repo.create_pending(conn, 100, "private", "Tester")
    assert chat.telegram_chat_id == 100
    assert chat.status == "pending"
    assert chat.approved_at is None
    assert chat.currency == "UAH"
    assert chat.timezone == "Europe/Kyiv"


def test_chat_ensure_admin_chat_first_time_creates_active(conn: sqlite3.Connection) -> None:
    chat = chat_repo.ensure_admin_chat(conn, 999, "Admin")
    assert chat.status == "active"
    assert chat.approved_at is not None
    assert chat.kind == "private"


def test_chat_ensure_admin_chat_idempotent(conn: sqlite3.Connection) -> None:
    first = chat_repo.ensure_admin_chat(conn, 999, "Admin")
    second = chat_repo.ensure_admin_chat(conn, 999, "Admin Renamed")
    assert second.approved_at == first.approved_at


def test_chat_set_status_active_stamps_approved_at(conn: sqlite3.Connection) -> None:
    chat_repo.create_pending(conn, 100, "private", "Tester")
    activated = chat_repo.set_status(conn, 100, "active")
    assert activated is not None
    assert activated.status == "active"
    assert activated.approved_at is not None


def test_chat_set_status_blocked_does_not_change_approved_at(conn: sqlite3.Connection) -> None:
    chat_repo.create_pending(conn, 100, "private", "Tester")
    activated = chat_repo.set_status(conn, 100, "active")
    assert activated is not None and activated.approved_at is not None
    blocked = chat_repo.set_status(conn, 100, "blocked")
    assert blocked is not None and blocked.status == "blocked"
    assert blocked.approved_at == activated.approved_at


def test_chat_set_status_unknown_chat_returns_none(conn: sqlite3.Connection) -> None:
    assert chat_repo.set_status(conn, 12345, "active") is None


def test_chat_list_by_status_filters(conn: sqlite3.Connection) -> None:
    chat_repo.create_pending(conn, 100, "private", "A")
    chat_repo.create_pending(conn, 200, "group", "B")
    chat_repo.set_status(conn, 100, "active")

    pending = chat_repo.list_by_status(conn, "pending")
    active = chat_repo.list_by_status(conn, "active")
    assert [c.telegram_chat_id for c in pending] == [200]
    assert [c.telegram_chat_id for c in active] == [100]


def test_chat_update_title_changes_only_when_different(conn: sqlite3.Connection) -> None:
    chat_repo.create_pending(conn, 100, "private", "Old name")
    chat_repo.update_title(conn, 100, "New name")
    chat = chat_repo.get_by_tg_id(conn, 100)
    assert chat is not None and chat.title == "New name"

    chat_repo.update_title(conn, 100, None)
    chat = chat_repo.get_by_tg_id(conn, 100)
    assert chat is not None and chat.title == "New name"


@pytest.fixture
def chat_id(conn: sqlite3.Connection) -> int:
    chat = chat_repo.ensure_admin_chat(conn, 999, "Admin")
    return chat.id


def test_category_create_and_get(conn: sqlite3.Connection, chat_id: int) -> None:
    cat = category_repo.create(conn, chat_id, "Еда", "expense")
    assert cat.name == "Еда"
    assert cat.kind == "expense"
    assert cat.is_archived is False

    fetched = category_repo.get_by_id(conn, cat.id)
    assert fetched == cat


def test_category_list_filters_by_kind_and_archived(conn: sqlite3.Connection, chat_id: int) -> None:
    cat_food = category_repo.create(conn, chat_id, "Еда", "expense")
    category_repo.create(conn, chat_id, "Зарплата", "income")
    category_repo.set_archived(conn, cat_food.id, True)

    expenses_visible = category_repo.list_for_chat(conn, chat_id, kind="expense")
    expenses_all = category_repo.list_for_chat(conn, chat_id, kind="expense", include_archived=True)
    incomes = category_repo.list_for_chat(conn, chat_id, kind="income")

    assert [c.name for c in expenses_visible] == []
    assert [c.name for c in expenses_all] == ["Еда"]
    assert [c.name for c in incomes] == ["Зарплата"]


def test_category_unique_per_chat(conn: sqlite3.Connection, chat_id: int) -> None:
    category_repo.create(conn, chat_id, "Прочее", "expense")
    with pytest.raises(sqlite3.IntegrityError):
        category_repo.create(conn, chat_id, "Прочее", "expense")


def test_seed_inserts_all_defaults(conn: sqlite3.Connection, chat_id: int) -> None:
    n = seed.seed_categories_for_chat(conn, chat_id)
    assert n == len(seed.DEFAULT_CATEGORIES)
    cats = category_repo.list_for_chat(conn, chat_id)
    assert len(cats) == len(seed.DEFAULT_CATEGORIES)


def test_seed_idempotent(conn: sqlite3.Connection, chat_id: int) -> None:
    seed.seed_categories_for_chat(conn, chat_id)
    second = seed.seed_categories_for_chat(conn, chat_id)
    assert second == 0


def test_transaction_create_and_get(conn: sqlite3.Connection, chat_id: int) -> None:
    cat = category_repo.create(conn, chat_id, "Еда", "expense")
    user_repo.upsert(conn, 999, "tester", "Test", None)
    tx = transaction_repo.create(
        conn,
        chat_id=chat_id,
        category_id=cat.id,
        amount=76.0,
        kind="expense",
        source="manual",
        raw_input="купил молоко 76",
        added_by_tg_user_id=999,
    )
    assert tx.amount == 76.0
    assert tx.kind == "expense"
    assert tx.source == "manual"
    assert tx.raw_input == "купил молоко 76"

    fetched = transaction_repo.get_by_id(conn, tx.id)
    assert fetched == tx


def test_transaction_list_in_period_filters_by_time(conn: sqlite3.Connection, chat_id: int) -> None:
    cat = category_repo.create(conn, chat_id, "Еда", "expense")
    now = now_utc()
    transaction_repo.create(
        conn, chat_id=chat_id, category_id=cat.id, amount=10.0,
        kind="expense", source="manual", occurred_at=now - timedelta(days=2),
    )
    in_window = transaction_repo.create(
        conn, chat_id=chat_id, category_id=cat.id, amount=20.0,
        kind="expense", source="manual", occurred_at=now - timedelta(hours=1),
    )
    transaction_repo.create(
        conn, chat_id=chat_id, category_id=cat.id, amount=30.0,
        kind="expense", source="manual", occurred_at=now + timedelta(days=1),
    )
    txs = transaction_repo.list_in_period(
        conn, chat_id, now - timedelta(days=1), now + timedelta(hours=1)
    )
    assert [t.id for t in txs] == [in_window.id]


def test_transaction_list_in_period_filters_by_kind(conn: sqlite3.Connection, chat_id: int) -> None:
    cat_income = category_repo.create(conn, chat_id, "Зарплата", "income")
    cat_expense = category_repo.create(conn, chat_id, "Еда", "expense")
    income = transaction_repo.create(
        conn, chat_id=chat_id, category_id=cat_income.id, amount=22000.0,
        kind="income", source="manual",
    )
    transaction_repo.create(
        conn, chat_id=chat_id, category_id=cat_expense.id, amount=76.0,
        kind="expense", source="manual",
    )
    now = now_utc()
    incomes = transaction_repo.list_in_period(
        conn, chat_id, now - timedelta(hours=1), now + timedelta(hours=1), kind="income"
    )
    assert [t.id for t in incomes] == [income.id]
