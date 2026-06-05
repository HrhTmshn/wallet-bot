import sqlite3
from datetime import timezone

import pytest

from wallet.domain.budget import check_today_spend, today_position
from wallet.infra.clock import now_utc, today_bounds_utc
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


def _seed_income(conn, chat_id, amount):
    cat = category_repo.create(conn, chat_id, "Зарплата", "income")
    when = now_utc()
    transaction_repo.create(
        conn, chat_id=chat_id, category_id=cat.id, amount=amount,
        kind="income", source="manual", occurred_at=when,
    )


def _seed_expense_today(conn, chat_id, amount):
    cat = category_repo.create(conn, chat_id, "Еда", "expense")
    start, _ = today_bounds_utc("Europe/Kyiv")
    when = start.replace(tzinfo=timezone.utc) if start.tzinfo is None else start
    transaction_repo.create(
        conn, chat_id=chat_id, category_id=cat.id, amount=amount,
        kind="expense", source="manual", occurred_at=when,
    )
    return cat


def test_under_target_no_warning(conn, chat):
    _seed_income(conn, chat, 15000)
    check = check_today_spend(conn, chat, "Europe/Kyiv", None, new_amount=100)
    assert check.over is False
    assert check.by == 0.0
    assert check.target_day == pytest.approx(500.0)
    assert check.today_spent == 0.0


def test_over_target_flags_warning(conn, chat):
    _seed_income(conn, chat, 15000)
    check = check_today_spend(conn, chat, "Europe/Kyiv", None, new_amount=700)
    assert check.over is True
    assert check.target_day == pytest.approx(500.0)
    assert check.today_after == 700.0
    assert check.by == pytest.approx(200.0)


def test_includes_already_spent_today(conn, chat):
    _seed_income(conn, chat, 15000)
    _seed_expense_today(conn, chat, 400)
    check = check_today_spend(conn, chat, "Europe/Kyiv", None, new_amount=150)
    assert check.today_spent == 400.0
    assert check.today_after == 550.0
    assert check.over is True
    assert check.by == pytest.approx(50.0)


def test_zero_target_means_no_warning(conn, chat):
    check = check_today_spend(conn, chat, "Europe/Kyiv", None, new_amount=99999)
    assert check.target_day == 0.0
    assert check.over is False
    assert check.by == 0.0


def test_savings_reduce_target(conn, chat):
    _seed_income(conn, chat, 22000)
    savings_cat = category_repo.create(conn, chat, "Накопления", "saving")
    transaction_repo.create(
        conn, chat_id=chat, category_id=savings_cat.id, amount=7000,
        kind="saving", source="manual", occurred_at=now_utc(),
    )
    check = check_today_spend(conn, chat, "Europe/Kyiv", None, new_amount=600)
    assert check.target_day == pytest.approx(500.0)
    assert check.over is True
    assert check.by == pytest.approx(100.0)


def test_pay_day_cycle_target_uses_cycle_length(conn, chat, monkeypatch):
    from datetime import datetime
    from wallet.domain import budget as budget_mod
    _seed_income(conn, chat, 15000)
    monkeypatch.setattr(
        budget_mod, "cycle_bounds_utc",
        lambda tz, pay_day: (
            datetime(2026, 5, 16, tzinfo=timezone.utc),
            datetime(2026, 6, 16, tzinfo=timezone.utc),
        ),
    )
    check = check_today_spend(conn, chat, "Europe/Kyiv", 15, new_amount=400)
    assert check.target_day == pytest.approx(15000 / 31)


def test_today_position_under_plan(conn, chat):
    _seed_income(conn, chat, 15000)
    _seed_expense_today(conn, chat, 200)
    pos = today_position(conn, chat, "Europe/Kyiv", None)
    assert pos.today_spent == 200.0
    assert pos.target_day == pytest.approx(500.0)
    assert pos.remaining == pytest.approx(300.0)
    assert pos.over is False


def test_today_position_over_plan(conn, chat):
    _seed_income(conn, chat, 15000)
    _seed_expense_today(conn, chat, 700)
    pos = today_position(conn, chat, "Europe/Kyiv", None)
    assert pos.today_spent == 700.0
    assert pos.remaining == pytest.approx(-200.0)
    assert pos.over is True


def test_today_position_no_target_means_not_over(conn, chat):
    pos = today_position(conn, chat, "Europe/Kyiv", None)
    assert pos.target_day == 0.0
    assert pos.over is False
