import sqlite3
from datetime import timedelta

import pytest

from wallet.infra.clock import now_utc
from wallet.storage import category_repo, chat_repo, transaction_repo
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
    ch = chat_repo.create_pending(conn, 6001, "private", "Edit Tester")
    chat_repo.set_status(conn, 6001, "active")
    return chat_repo.get_by_tg_id(conn, 6001)


@pytest.fixture
def category(conn: sqlite3.Connection, chat):
    return category_repo.create(conn, chat.id, "Еда", "expense")


def _mk_tx(conn, chat_id: int, category_id: int, **kw):
    defaults = dict(
        amount=100.0, kind="expense", source="manual",
    )
    defaults.update(kw)
    return transaction_repo.create(
        conn, chat_id=chat_id, category_id=category_id, **defaults
    )


def test_list_recent_returns_in_desc_order(conn, chat, category) -> None:
    now = now_utc()
    a = _mk_tx(conn, chat.id, category.id, amount=10, occurred_at=now - timedelta(days=3))
    b = _mk_tx(conn, chat.id, category.id, amount=20, occurred_at=now - timedelta(days=1))
    c = _mk_tx(conn, chat.id, category.id, amount=30, occurred_at=now)

    txs = transaction_repo.list_recent(conn, chat.id, limit=10)
    assert [t.id for t in txs] == [c.id, b.id, a.id]


def test_list_recent_pagination(conn, chat, category) -> None:
    now = now_utc()
    ids = [
        _mk_tx(conn, chat.id, category.id, amount=i, occurred_at=now - timedelta(hours=i)).id
        for i in range(15)
    ]
    page1 = transaction_repo.list_recent(conn, chat.id, limit=10, offset=0)
    page2 = transaction_repo.list_recent(conn, chat.id, limit=10, offset=10)
    assert [t.id for t in page1] == ids[:10]
    assert [t.id for t in page2] == ids[10:15]
    assert len(page2) == 5


def test_list_recent_isolated_by_chat(conn, chat, category) -> None:
    other = chat_repo.create_pending(conn, 6002, "private", "Other")
    chat_repo.set_status(conn, 6002, "active")
    other_chat = chat_repo.get_by_tg_id(conn, 6002)
    other_cat = category_repo.create(conn, other_chat.id, "Еда", "expense")

    mine = _mk_tx(conn, chat.id, category.id, amount=50)
    theirs = _mk_tx(conn, other_chat.id, other_cat.id, amount=60)

    mine_list = transaction_repo.list_recent(conn, chat.id, limit=10)
    theirs_list = transaction_repo.list_recent(conn, other_chat.id, limit=10)
    assert [t.id for t in mine_list] == [mine.id]
    assert [t.id for t in theirs_list] == [theirs.id]


def test_count_for_chat(conn, chat, category) -> None:
    assert transaction_repo.count_for_chat(conn, chat.id) == 0
    _mk_tx(conn, chat.id, category.id)
    _mk_tx(conn, chat.id, category.id)
    assert transaction_repo.count_for_chat(conn, chat.id) == 2


def test_update_amount(conn, chat, category) -> None:
    tx = _mk_tx(conn, chat.id, category.id, amount=100)
    assert transaction_repo.update_amount(conn, tx.id, chat.id, 250.5) is True
    refetched = transaction_repo.get_by_id(conn, tx.id)
    assert refetched.amount == 250.5


def test_update_amount_wrong_chat_does_nothing(conn, chat, category) -> None:
    tx = _mk_tx(conn, chat.id, category.id, amount=100)
    assert transaction_repo.update_amount(conn, tx.id, chat_id=99999, amount=999) is False
    refetched = transaction_repo.get_by_id(conn, tx.id)
    assert refetched.amount == 100


def test_update_note_to_string_and_to_none(conn, chat, category) -> None:
    tx = _mk_tx(conn, chat.id, category.id, note="молоко")
    transaction_repo.update_note(conn, tx.id, chat.id, "хлеб")
    assert transaction_repo.get_by_id(conn, tx.id).note == "хлеб"
    transaction_repo.update_note(conn, tx.id, chat.id, None)
    assert transaction_repo.get_by_id(conn, tx.id).note is None


def test_update_occurred_at_persists_utc(conn, chat, category) -> None:
    tx = _mk_tx(conn, chat.id, category.id)
    new_when = now_utc() - timedelta(days=5)
    assert transaction_repo.update_occurred_at(conn, tx.id, chat.id, new_when) is True
    refetched = transaction_repo.get_by_id(conn, tx.id)
    assert abs((refetched.occurred_at - new_when).total_seconds()) < 1


def test_update_category(conn, chat, category) -> None:
    other_cat = category_repo.create(conn, chat.id, "Транспорт", "expense")
    tx = _mk_tx(conn, chat.id, category.id)
    assert transaction_repo.update_category(conn, tx.id, chat.id, other_cat.id) is True
    refetched = transaction_repo.get_by_id(conn, tx.id)
    assert refetched.category_id == other_cat.id


def test_update_kind_keeps_lump(conn, chat, category) -> None:
    tx = _mk_tx(conn, chat.id, category.id, is_lump_sum=True)
    transaction_repo.update_kind(conn, tx.id, chat.id, "saving")
    refetched = transaction_repo.get_by_id(conn, tx.id)
    assert refetched.kind == "saving"
    assert refetched.is_lump_sum is True


def test_update_kind_resets_lump_when_asked(conn, chat, category) -> None:
    tx = _mk_tx(conn, chat.id, category.id, is_lump_sum=True)
    transaction_repo.update_kind(conn, tx.id, chat.id, "income", reset_lump=True)
    refetched = transaction_repo.get_by_id(conn, tx.id)
    assert refetched.kind == "income"
    assert refetched.is_lump_sum is False


def test_update_is_lump_sum_toggle(conn, chat, category) -> None:
    tx = _mk_tx(conn, chat.id, category.id, is_lump_sum=False)
    transaction_repo.update_is_lump_sum(conn, tx.id, chat.id, True)
    assert transaction_repo.get_by_id(conn, tx.id).is_lump_sum is True
    transaction_repo.update_is_lump_sum(conn, tx.id, chat.id, False)
    assert transaction_repo.get_by_id(conn, tx.id).is_lump_sum is False


def test_delete_returns_true_and_removes(conn, chat, category) -> None:
    tx = _mk_tx(conn, chat.id, category.id)
    assert transaction_repo.delete(conn, tx.id, chat.id) is True
    assert transaction_repo.get_by_id(conn, tx.id) is None


def test_delete_idempotent(conn, chat, category) -> None:
    tx = _mk_tx(conn, chat.id, category.id)
    assert transaction_repo.delete(conn, tx.id, chat.id) is True
    assert transaction_repo.delete(conn, tx.id, chat.id) is False


def test_delete_wrong_chat_does_nothing(conn, chat, category) -> None:
    tx = _mk_tx(conn, chat.id, category.id)
    assert transaction_repo.delete(conn, tx.id, chat_id=99999) is False
    assert transaction_repo.get_by_id(conn, tx.id) is not None
