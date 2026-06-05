import sqlite3

import pytest

from wallet.storage import chat_repo, user_repo
from wallet.storage.db import migrations_dir, run_migrations


@pytest.fixture
def conn() -> sqlite3.Connection:
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    run_migrations(c, migrations_dir())
    yield c
    c.close()


def test_migrations_apply_once(conn: sqlite3.Connection) -> None:
    version = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
    assert version == 1


def test_migrations_idempotent_on_second_run(conn: sqlite3.Connection) -> None:
    final = run_migrations(conn, migrations_dir())
    assert final == 1
    rows = conn.execute("SELECT COUNT(*) FROM schema_version").fetchone()[0]
    assert rows == 1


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
