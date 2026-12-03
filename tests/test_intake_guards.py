import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from wallet.ai.schemas import ParsedTransaction
from wallet.storage import category_repo, chat_repo
from wallet.storage.db import migrations_dir, run_migrations
from wallet.telegram.routers.text import _drop_bad_receipt_date, _match_category_kind

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)


def _tx(**kw):
    base = {"kind": "expense", "amount": 50.0, "category_name": "Еда"}
    base.update(kw)
    return ParsedTransaction(**base)


@pytest.mark.parametrize("occurred,kept", [
    (None, True),
    (NOW - timedelta(days=2), True),
    (datetime(2018, 3, 15, 10, tzinfo=timezone.utc), False),
    (NOW + timedelta(days=5), False),
])
def test_receipt_date_out_of_range_dropped(occurred, kept):
    out = _drop_bad_receipt_date(_tx(occurred_at=occurred), NOW)
    assert out.occurred_at == (occurred if kept else None)


@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    run_migrations(c, migrations_dir())
    yield c
    c.close()


def test_category_of_other_kind_replaced(conn):
    ch = chat_repo.create_pending(conn, 7001, "private", "T")
    category_repo.create(conn, ch.id, "Подарки", "income")
    category_repo.create(conn, ch.id, "Еда", "expense")
    category_repo.create(conn, ch.id, "Прочее", "expense")
    out = _match_category_kind(conn, ch.id, _tx(category_name="Подарки", note="цветы"))
    assert out.category_name == "Прочее" and out.kind == "expense"
    same = _match_category_kind(conn, ch.id, _tx(category_name="Еда"))
    assert same.category_name == "Еда"
    new = _match_category_kind(conn, ch.id, _tx(category_name="Хобби", is_new_category=True))
    assert new.category_name == "Хобби"
