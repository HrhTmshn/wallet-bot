import json
import sqlite3
from datetime import timedelta

import pytest

from wallet.infra.clock import now_utc
from wallet.storage import chat_repo, pending_repo
from wallet.storage.db import migrations_dir, run_migrations


@pytest.fixture
def conn() -> sqlite3.Connection:
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = ON")
    run_migrations(c, migrations_dir())
    yield c
    c.close()


@pytest.fixture
def chat(conn: sqlite3.Connection):
    ch = chat_repo.create_pending(conn, 5001, "private", "Pending Tester")
    chat_repo.set_status(conn, 5001, "active")
    return chat_repo.get_by_tg_id(conn, 5001)


def _tx_json(amount: float = 100.0, kind: str = "expense") -> str:
    return json.dumps([{
        "kind": kind,
        "amount": amount,
        "category_name": "Еда",
        "is_new_category": False,
        "is_lump_sum": False,
        "note": None,
        "occurred_at": None,
    }])


def test_create_and_get(conn: sqlite3.Connection, chat) -> None:
    p = pending_repo.create(
        conn,
        chat_id=chat.id,
        raw_text="купил молоко 76",
        transactions_json=_tx_json(76),
        source="text",
        confidence=0.95,
    )
    assert p.id > 0
    assert p.preview_msg_id is None
    assert p.raw_text == "купил молоко 76"
    assert p.confidence == 0.95

    fetched = pending_repo.get_by_id(conn, p.id)
    assert fetched is not None
    assert fetched.id == p.id
    assert fetched.raw_text == "купил молоко 76"


def test_get_missing_returns_none(conn: sqlite3.Connection) -> None:
    assert pending_repo.get_by_id(conn, 999_999) is None


def test_set_preview_msg_id(conn: sqlite3.Connection, chat) -> None:
    p = pending_repo.create(
        conn, chat_id=chat.id, raw_text="x", transactions_json=_tx_json(),
        source="text", confidence=1.0,
    )
    pending_repo.set_preview_msg_id(conn, p.id, 12345)
    refetched = pending_repo.get_by_id(conn, p.id)
    assert refetched.preview_msg_id == 12345


def test_update_transactions_persists_new_json(conn: sqlite3.Connection, chat) -> None:
    p = pending_repo.create(
        conn, chat_id=chat.id, raw_text="x", transactions_json=_tx_json(50),
        source="text", confidence=1.0,
    )
    new_json = _tx_json(200)
    pending_repo.update_transactions(conn, p.id, new_json)
    refetched = pending_repo.get_by_id(conn, p.id)
    assert refetched.transactions_json == new_json


def test_delete_removes_row(conn: sqlite3.Connection, chat) -> None:
    p = pending_repo.create(
        conn, chat_id=chat.id, raw_text="x", transactions_json=_tx_json(),
        source="text", confidence=1.0,
    )
    assert pending_repo.delete(conn, p.id) is True
    assert pending_repo.get_by_id(conn, p.id) is None


def test_delete_idempotent(conn: sqlite3.Connection, chat) -> None:
    p = pending_repo.create(
        conn, chat_id=chat.id, raw_text="x", transactions_json=_tx_json(),
        source="text", confidence=1.0,
    )
    assert pending_repo.delete(conn, p.id) is True
    assert pending_repo.delete(conn, p.id) is False


def test_two_pending_rows_coexist(conn: sqlite3.Connection, chat) -> None:
    a = pending_repo.create(
        conn, chat_id=chat.id, raw_text="первое", transactions_json=_tx_json(40),
        source="voice", confidence=0.9,
    )
    b = pending_repo.create(
        conn, chat_id=chat.id, raw_text="второе", transactions_json=_tx_json(15),
        source="voice", confidence=0.9,
    )
    assert a.id != b.id
    assert pending_repo.get_by_id(conn, a.id).raw_text == "первое"
    assert pending_repo.get_by_id(conn, b.id).raw_text == "второе"
    pending_repo.delete(conn, a.id)
    assert pending_repo.get_by_id(conn, a.id) is None
    assert pending_repo.get_by_id(conn, b.id) is not None


def test_chat_cascade_deletes_pending(conn: sqlite3.Connection, chat) -> None:
    p = pending_repo.create(
        conn, chat_id=chat.id, raw_text="x", transactions_json=_tx_json(),
        source="text", confidence=1.0,
    )
    chat_repo.delete_by_tg_id(conn, chat.telegram_chat_id)
    assert pending_repo.get_by_id(conn, p.id) is None


def test_delete_older_than_purges_old_rows(conn: sqlite3.Connection, chat) -> None:
    p = pending_repo.create(
        conn, chat_id=chat.id, raw_text="x", transactions_json=_tx_json(),
        source="text", confidence=1.0,
    )
    fresh = pending_repo.create(
        conn, chat_id=chat.id, raw_text="fresh", transactions_json=_tx_json(),
        source="text", confidence=1.0,
    )
    old_ts = (now_utc() - timedelta(hours=48)).isoformat(timespec="seconds")
    conn.execute(
        "UPDATE pending_extractions SET created_at = ? WHERE id = ?",
        (old_ts, p.id),
    )
    conn.commit()

    purged = pending_repo.delete_older_than(conn, hours=24)
    assert purged == 1
    assert pending_repo.get_by_id(conn, p.id) is None
    assert pending_repo.get_by_id(conn, fresh.id) is not None


def test_delete_older_than_nothing_to_purge(conn: sqlite3.Connection, chat) -> None:
    pending_repo.create(
        conn, chat_id=chat.id, raw_text="x", transactions_json=_tx_json(),
        source="text", confidence=1.0,
    )
    assert pending_repo.delete_older_than(conn, hours=24) == 0


def test_set_awaiting_new_cat(conn: sqlite3.Connection, chat) -> None:
    p = pending_repo.create(
        conn, chat_id=chat.id, raw_text="x", transactions_json=_tx_json(),
        source="text", confidence=1.0,
    )
    assert pending_repo.get_by_id(conn, p.id).awaiting_new_cat_for_idx is None

    pending_repo.set_awaiting_new_cat(conn, p.id, 2)
    assert pending_repo.get_by_id(conn, p.id).awaiting_new_cat_for_idx == 2

    pending_repo.set_awaiting_new_cat(conn, p.id, None)
    assert pending_repo.get_by_id(conn, p.id).awaiting_new_cat_for_idx is None


def test_find_by_preview_msg_id(conn: sqlite3.Connection, chat) -> None:
    p = pending_repo.create(
        conn, chat_id=chat.id, raw_text="x", transactions_json=_tx_json(),
        source="text", confidence=1.0,
    )
    pending_repo.set_preview_msg_id(conn, p.id, 777)

    found = pending_repo.find_by_preview_msg_id(conn, chat.id, 777)
    assert found is not None
    assert found.id == p.id

    assert pending_repo.find_by_preview_msg_id(conn, chat.id, 9999) is None


def test_find_by_preview_msg_id_isolated_by_chat(conn: sqlite3.Connection, chat) -> None:
    other_chat = chat_repo.create_pending(conn, 7777, "private", "Other")
    chat_repo.set_status(conn, 7777, "active")
    other = chat_repo.get_by_tg_id(conn, 7777)

    p = pending_repo.create(
        conn, chat_id=chat.id, raw_text="x", transactions_json=_tx_json(),
        source="text", confidence=1.0,
    )
    pending_repo.set_preview_msg_id(conn, p.id, 555)

    assert pending_repo.find_by_preview_msg_id(conn, chat.id, 555) is not None
    assert pending_repo.find_by_preview_msg_id(conn, other.id, 555) is None
