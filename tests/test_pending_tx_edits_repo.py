import sqlite3
from datetime import timedelta

import pytest

from wallet.infra.clock import now_utc
from wallet.storage import category_repo, chat_repo, pending_tx_edits_repo, transaction_repo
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
    ch = chat_repo.create_pending(conn, 7001, "private", "Edit Pending Tester")
    chat_repo.set_status(conn, 7001, "active")
    return chat_repo.get_by_tg_id(conn, 7001)


@pytest.fixture
def tx(conn: sqlite3.Connection, chat):
    cat = category_repo.create(conn, chat.id, "Еда", "expense")
    return transaction_repo.create(
        conn, chat_id=chat.id, category_id=cat.id, amount=100.0,
        kind="expense", source="manual",
    )


def test_create_and_get(conn, chat, tx) -> None:
    e = pending_tx_edits_repo.create(
        conn, chat_id=chat.id, prompt_msg_id=555, transaction_id=tx.id,
        field="amount", card_msg_id=444, list_page=0,
    )
    assert e.transaction_id == tx.id
    assert e.field == "amount"
    assert e.card_msg_id == 444
    assert e.list_page == 0

    fetched = pending_tx_edits_repo.get_by_prompt_msg(conn, chat.id, 555)
    assert fetched is not None
    assert fetched.prompt_msg_id == 555


def test_get_missing_returns_none(conn, chat) -> None:
    assert pending_tx_edits_repo.get_by_prompt_msg(conn, chat.id, 999) is None


def test_delete_removes_row(conn, chat, tx) -> None:
    pending_tx_edits_repo.create(
        conn, chat_id=chat.id, prompt_msg_id=555, transaction_id=tx.id,
        field="note", card_msg_id=444, list_page=0,
    )
    assert pending_tx_edits_repo.delete(conn, chat.id, 555) is True
    assert pending_tx_edits_repo.get_by_prompt_msg(conn, chat.id, 555) is None
    assert pending_tx_edits_repo.delete(conn, chat.id, 555) is False


def test_create_replaces_on_conflict(conn, chat, tx) -> None:
    pending_tx_edits_repo.create(
        conn, chat_id=chat.id, prompt_msg_id=555, transaction_id=tx.id,
        field="amount", card_msg_id=100, list_page=0,
    )
    pending_tx_edits_repo.create(
        conn, chat_id=chat.id, prompt_msg_id=555, transaction_id=tx.id,
        field="note", card_msg_id=200, list_page=1,
    )
    fetched = pending_tx_edits_repo.get_by_prompt_msg(conn, chat.id, 555)
    assert fetched.field == "note"
    assert fetched.card_msg_id == 200
    assert fetched.list_page == 1


def test_isolated_by_chat(conn, chat, tx) -> None:
    other = chat_repo.create_pending(conn, 7002, "private", "Other")
    chat_repo.set_status(conn, 7002, "active")
    other_chat = chat_repo.get_by_tg_id(conn, 7002)

    pending_tx_edits_repo.create(
        conn, chat_id=chat.id, prompt_msg_id=555, transaction_id=tx.id,
        field="amount", card_msg_id=100, list_page=0,
    )
    assert pending_tx_edits_repo.get_by_prompt_msg(conn, chat.id, 555) is not None
    assert pending_tx_edits_repo.get_by_prompt_msg(conn, other_chat.id, 555) is None


def test_chat_cascade_deletes_edit(conn, chat, tx) -> None:
    pending_tx_edits_repo.create(
        conn, chat_id=chat.id, prompt_msg_id=555, transaction_id=tx.id,
        field="amount", card_msg_id=100, list_page=0,
    )
    chat_repo.delete_by_tg_id(conn, chat.telegram_chat_id)
    assert pending_tx_edits_repo.get_by_prompt_msg(conn, chat.id, 555) is None


def test_transaction_delete_cascades_to_pending_edit(conn, chat, tx) -> None:
    pending_tx_edits_repo.create(
        conn, chat_id=chat.id, prompt_msg_id=555, transaction_id=tx.id,
        field="amount", card_msg_id=100, list_page=0,
    )
    transaction_repo.delete(conn, tx.id, chat.id)
    assert pending_tx_edits_repo.get_by_prompt_msg(conn, chat.id, 555) is None


def test_cleanup_stale_removes_old(conn, chat, tx) -> None:
    fresh = pending_tx_edits_repo.create(
        conn, chat_id=chat.id, prompt_msg_id=100, transaction_id=tx.id,
        field="amount", card_msg_id=10, list_page=0,
    )
    stale = pending_tx_edits_repo.create(
        conn, chat_id=chat.id, prompt_msg_id=200, transaction_id=tx.id,
        field="note", card_msg_id=20, list_page=0,
    )
    old_ts = (now_utc() - timedelta(hours=48)).isoformat(timespec="seconds")
    conn.execute(
        "UPDATE pending_tx_edits SET created_at = ? WHERE prompt_msg_id = ?",
        (old_ts, stale.prompt_msg_id),
    )
    conn.commit()

    purged = pending_tx_edits_repo.cleanup_stale(conn, hours=24)
    assert purged == 1
    assert pending_tx_edits_repo.get_by_prompt_msg(conn, chat.id, 100) is not None
    assert pending_tx_edits_repo.get_by_prompt_msg(conn, chat.id, 200) is None


def test_cleanup_stale_nothing_to_purge(conn, chat, tx) -> None:
    pending_tx_edits_repo.create(
        conn, chat_id=chat.id, prompt_msg_id=100, transaction_id=tx.id,
        field="amount", card_msg_id=10, list_page=0,
    )
    assert pending_tx_edits_repo.cleanup_stale(conn, hours=24) == 0
