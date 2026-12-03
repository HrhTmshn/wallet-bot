import sqlite3
from datetime import datetime, timezone

import pytest

from wallet.domain.budget import check_today_spend, today_position
from wallet.storage import category_repo, chat_repo, transaction_repo
from wallet.storage.db import migrations_dir, run_migrations

CYCLE_START = datetime(2026, 6, 1, tzinfo=timezone.utc)
CYCLE_END = datetime(2026, 7, 1, tzinfo=timezone.utc)
TODAY_START = datetime(2026, 6, 5, 21, 0, tzinfo=timezone.utc)
TODAY_END = datetime(2026, 6, 6, 21, 0, tzinfo=timezone.utc)
NOW_REF = datetime(2026, 6, 6, 12, 0, tzinfo=timezone.utc)
IN_PERIOD = datetime(2026, 6, 3, 12, 0, tzinfo=timezone.utc)
IN_TODAY = datetime(2026, 6, 6, 9, 0, tzinfo=timezone.utc)
DAYS_REMAINING = 25  # from NOW_REF (12:00 UTC June 6) to CYCLE_END = ceil(24.5)


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    from wallet.domain import budget as budget_mod
    monkeypatch.setattr(
        budget_mod, "cycle_bounds_utc",
        lambda tz, pay_day, ref=None: (CYCLE_START, CYCLE_END),
    )
    monkeypatch.setattr(
        budget_mod, "today_bounds_utc",
        lambda tz: (TODAY_START, TODAY_END),
    )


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
    transaction_repo.create(
        conn, chat_id=chat_id, category_id=cat.id, amount=amount,
        kind="income", source="manual", occurred_at=IN_PERIOD,
    )


def _seed_expense_today(conn, chat_id, amount, *, is_lump_sum=False):
    cat = category_repo.create(conn, chat_id, "Еда", "expense")
    transaction_repo.create(
        conn, chat_id=chat_id, category_id=cat.id, amount=amount,
        kind="expense", source="manual", occurred_at=IN_TODAY,
        is_lump_sum=is_lump_sum,
    )
    return cat


def _seed_lump_in_period(conn, chat_id, amount):
    cat = category_repo.create(conn, chat_id, "Одежда", "expense")
    transaction_repo.create(
        conn, chat_id=chat_id, category_id=cat.id, amount=amount,
        kind="expense", source="manual", occurred_at=IN_PERIOD,
        is_lump_sum=True,
    )


def test_under_target_no_warning(conn, chat):
    _seed_income(conn, chat, 15000)
    check = check_today_spend(conn, chat, "Europe/Kyiv", None, new_amount=100, ref=NOW_REF)
    expected_target = 15000 / DAYS_REMAINING
    assert check.target_day == pytest.approx(expected_target)
    assert check.over is False
    assert check.by == 0.0


def test_over_target_flags_warning(conn, chat):
    _seed_income(conn, chat, 15000)
    check = check_today_spend(conn, chat, "Europe/Kyiv", None, new_amount=900, ref=NOW_REF)
    expected_target = 15000 / DAYS_REMAINING
    assert check.over is True
    assert check.by == pytest.approx(900 - expected_target)


def test_includes_already_spent_today(conn, chat):
    _seed_income(conn, chat, 15000)
    _seed_expense_today(conn, chat, 400)
    check = check_today_spend(conn, chat, "Europe/Kyiv", None, new_amount=300, ref=NOW_REF)
    assert check.today_spent == 400.0
    assert check.today_after == 700.0


def test_lump_today_excluded_from_today_spent(conn, chat):
    _seed_income(conn, chat, 15000)
    _seed_expense_today(conn, chat, 5000, is_lump_sum=True)
    check = check_today_spend(conn, chat, "Europe/Kyiv", None, new_amount=100, ref=NOW_REF)
    assert check.today_spent == 0.0
    assert check.over is False


def test_lump_in_cycle_lowers_target(conn, chat):
    _seed_income(conn, chat, 15000)
    _seed_lump_in_period(conn, chat, 3000)
    check = check_today_spend(conn, chat, "Europe/Kyiv", None, new_amount=0, ref=NOW_REF)
    expected_target = (15000 - 3000) / DAYS_REMAINING
    assert check.target_day == pytest.approx(expected_target)


def test_zero_target_means_no_warning(conn, chat):
    check = check_today_spend(conn, chat, "Europe/Kyiv", None, new_amount=99999, ref=NOW_REF)
    assert check.target_day == 0.0
    assert check.over is False


def test_savings_reduce_target(conn, chat):
    _seed_income(conn, chat, 22000)
    savings_cat = category_repo.create(conn, chat, "Накопления", "saving")
    transaction_repo.create(
        conn, chat_id=chat, category_id=savings_cat.id, amount=7000,
        kind="saving", source="manual", occurred_at=IN_PERIOD,
    )
    check = check_today_spend(conn, chat, "Europe/Kyiv", None, new_amount=0, ref=NOW_REF)
    expected_target = (22000 - 7000) / DAYS_REMAINING
    assert check.target_day == pytest.approx(expected_target)


def test_today_position_under_plan(conn, chat):
    _seed_income(conn, chat, 15000)
    _seed_expense_today(conn, chat, 200)
    pos = today_position(conn, chat, "Europe/Kyiv", None, ref=NOW_REF)
    expected_target = (15000 - 200) / DAYS_REMAINING
    assert pos.today_spent == 200.0
    assert pos.target_day == pytest.approx(expected_target)
    assert pos.remaining == pytest.approx(expected_target - 200)
    assert pos.over is False


def test_today_position_over_plan(conn, chat):
    _seed_income(conn, chat, 1000)
    _seed_expense_today(conn, chat, 200)
    pos = today_position(conn, chat, "Europe/Kyiv", None, ref=NOW_REF)
    expected_target = max(0, 1000 - 200) / DAYS_REMAINING  # = 32
    assert pos.today_spent == 200.0
    assert pos.target_day == pytest.approx(expected_target)
    assert pos.over is True
    assert pos.remaining == pytest.approx(expected_target - 200)


def test_today_position_target_shrinks_with_spending(conn, chat):
    _seed_income(conn, chat, 1500)
    _seed_expense_today(conn, chat, 600)
    pos = today_position(conn, chat, "Europe/Kyiv", None, ref=NOW_REF)
    expected_target = (1500 - 600) / DAYS_REMAINING
    assert pos.target_day == pytest.approx(expected_target)


def test_today_position_ignores_today_lump(conn, chat):
    _seed_income(conn, chat, 15000)
    _seed_expense_today(conn, chat, 5000, is_lump_sum=True)
    pos = today_position(conn, chat, "Europe/Kyiv", None, ref=NOW_REF)
    assert pos.today_spent == 0.0


def test_today_position_no_target_means_not_over(conn, chat):
    pos = today_position(conn, chat, "Europe/Kyiv", None, ref=NOW_REF)
    assert pos.target_day == 0.0
    assert pos.over is False


PREV_CYCLE = datetime(2026, 5, 15, 12, 0, tzinfo=timezone.utc)


def test_prior_cycle_balance_carries_into_target(conn, chat):
    # Income logged in the previous cycle (outside CYCLE_START..CYCLE_END).
    # Perpetual wallet includes it; cycle-scoped income would be 0.
    cat = category_repo.create(conn, chat, "Зарплата", "income")
    transaction_repo.create(
        conn, chat_id=chat, category_id=cat.id, amount=10000,
        kind="income", source="manual", occurred_at=PREV_CYCLE,
    )
    check = check_today_spend(conn, chat, "Europe/Kyiv", None, new_amount=0, ref=NOW_REF)
    assert check.target_day == pytest.approx(10000 / DAYS_REMAINING)


def test_max_daily_plan_caps_target(conn, chat):
    _seed_income(conn, chat, 25000)  # raw target 25000/25 = 1000
    capped = check_today_spend(
        conn, chat, "Europe/Kyiv", None, new_amount=0, ref=NOW_REF, max_daily_plan=300
    )
    assert capped.target_day == pytest.approx(300.0)


def test_max_daily_plan_above_target_has_no_effect(conn, chat):
    _seed_income(conn, chat, 25000)
    check = check_today_spend(
        conn, chat, "Europe/Kyiv", None, new_amount=0, ref=NOW_REF, max_daily_plan=5000
    )
    assert check.target_day == pytest.approx(25000 / DAYS_REMAINING)


def test_withdrawal_raises_target(conn, chat):
    # A savings withdrawal puts money back into the wallet → the daily target grows.
    _seed_income(conn, chat, 10000)
    cat = category_repo.create(conn, chat, "Возврат из накоплений", "withdrawal")
    transaction_repo.create(
        conn, chat_id=chat, category_id=cat.id, amount=2000,
        kind="withdrawal", source="manual", occurred_at=IN_PERIOD,
    )
    check = check_today_spend(conn, chat, "Europe/Kyiv", None, new_amount=0, ref=NOW_REF)
    assert check.target_day == pytest.approx(12000 / DAYS_REMAINING)
