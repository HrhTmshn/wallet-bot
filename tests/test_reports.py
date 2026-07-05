import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from wallet.domain.budget import MonthBudget, build_cycle_budget
from wallet.infra.clock import week_bounds_utc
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


def _make_categories(conn, chat_id):
    food = category_repo.create(conn, chat_id, "Еда", "expense")
    transport = category_repo.create(conn, chat_id, "Транспорт", "expense")
    salary = category_repo.create(conn, chat_id, "Зарплата", "income")
    savings = category_repo.create(conn, chat_id, "Накопления", "saving")
    return food, transport, salary, savings


def test_week_bounds_utc_is_seven_days():
    start, end = week_bounds_utc("Europe/Kyiv")
    assert (end - start) == timedelta(days=7)


def test_week_bounds_starts_on_monday_local():
    from zoneinfo import ZoneInfo
    tz = ZoneInfo("Europe/Kyiv")
    start, _ = week_bounds_utc("Europe/Kyiv")
    local = start.astimezone(tz)
    assert local.weekday() == 0
    assert local.hour == 0
    assert local.minute == 0


def test_sum_by_kind_empty(conn, chat):
    start = datetime(2026, 6, 1, tzinfo=timezone.utc)
    end = datetime(2026, 7, 1, tzinfo=timezone.utc)
    totals = transaction_repo.sum_by_kind(conn, chat, start, end)
    assert totals == {}


def test_sum_by_kind_groups_correctly(conn, chat):
    food, _, salary, savings = _make_categories(conn, chat)
    when = datetime(2026, 6, 10, 12, 0, tzinfo=timezone.utc)
    transaction_repo.create(conn, chat_id=chat, category_id=salary.id,
                            amount=22000, kind="income", source="manual", occurred_at=when)
    transaction_repo.create(conn, chat_id=chat, category_id=savings.id,
                            amount=7000, kind="saving", source="manual", occurred_at=when)
    transaction_repo.create(conn, chat_id=chat, category_id=food.id,
                            amount=200, kind="expense", source="manual", occurred_at=when)
    transaction_repo.create(conn, chat_id=chat, category_id=food.id,
                            amount=300, kind="expense", source="manual", occurred_at=when)

    start = datetime(2026, 6, 1, tzinfo=timezone.utc)
    end = datetime(2026, 7, 1, tzinfo=timezone.utc)
    totals = transaction_repo.sum_by_kind(conn, chat, start, end)
    assert totals == {"income": 22000.0, "saving": 7000.0, "expense": 500.0}


def test_sum_by_kind_respects_period(conn, chat):
    food, _, _, _ = _make_categories(conn, chat)
    in_period = datetime(2026, 6, 10, tzinfo=timezone.utc)
    out_of_period = datetime(2026, 5, 30, tzinfo=timezone.utc)
    transaction_repo.create(conn, chat_id=chat, category_id=food.id,
                            amount=100, kind="expense", source="manual", occurred_at=in_period)
    transaction_repo.create(conn, chat_id=chat, category_id=food.id,
                            amount=999, kind="expense", source="manual", occurred_at=out_of_period)

    start = datetime(2026, 6, 1, tzinfo=timezone.utc)
    end = datetime(2026, 7, 1, tzinfo=timezone.utc)
    totals = transaction_repo.sum_by_kind(conn, chat, start, end)
    assert totals == {"expense": 100.0}


def test_aggregate_by_category_orders_by_total_desc(conn, chat):
    food, transport, _, _ = _make_categories(conn, chat)
    when = datetime(2026, 6, 10, tzinfo=timezone.utc)
    transaction_repo.create(conn, chat_id=chat, category_id=food.id,
                            amount=300, kind="expense", source="manual", occurred_at=when)
    transaction_repo.create(conn, chat_id=chat, category_id=transport.id,
                            amount=500, kind="expense", source="manual", occurred_at=when)

    start = datetime(2026, 6, 1, tzinfo=timezone.utc)
    end = datetime(2026, 7, 1, tzinfo=timezone.utc)
    rows = transaction_repo.aggregate_by_category(conn, chat, start, end)
    assert rows == [("Транспорт", "expense", 500.0), ("Еда", "expense", 300.0)]


def test_aggregate_by_category_filters_by_kind(conn, chat):
    food, _, salary, _ = _make_categories(conn, chat)
    when = datetime(2026, 6, 10, tzinfo=timezone.utc)
    transaction_repo.create(conn, chat_id=chat, category_id=food.id,
                            amount=200, kind="expense", source="manual", occurred_at=when)
    transaction_repo.create(conn, chat_id=chat, category_id=salary.id,
                            amount=22000, kind="income", source="manual", occurred_at=when)

    start = datetime(2026, 6, 1, tzinfo=timezone.utc)
    end = datetime(2026, 7, 1, tzinfo=timezone.utc)
    rows = transaction_repo.aggregate_by_category(conn, chat, start, end, kind="expense")
    assert rows == [("Еда", "expense", 200.0)]


def _budget(income=0, saving=0, expense=0, lump=0, withdrawal=0, max_daily_plan=None):
    return MonthBudget(
        period_start_utc=datetime(2026, 6, 1, tzinfo=timezone.utc),
        period_end_utc=datetime(2026, 7, 1, tzinfo=timezone.utc),
        income_total=income, saving_total=saving, expense_total=expense,
        lump_total=lump,
        withdrawal_total=withdrawal,
        wallet_balance=income - saving - expense + withdrawal,
        savings_balance=saving - withdrawal,
        max_daily_plan=max_daily_plan,
    )


def test_budget_available_excludes_savings():
    b = _budget(income=22000, saving=7000, expense=0)
    assert b.available == 15000.0


def test_budget_remaining_subtracts_expense():
    b = _budget(income=22000, saving=7000, expense=5000)
    assert b.remaining == 10000.0


def test_budget_target_day_divides_available_by_period_days():
    b = _budget(income=22000, saving=7000)
    assert b.days_in_period() == 30
    assert b.target_day() == pytest.approx(500.0)


def test_budget_days_remaining_on_first_day():
    b = _budget()
    ref = datetime(2026, 6, 1, 0, 0, 0, tzinfo=timezone.utc)
    assert b.days_remaining(ref=ref) == 30


def test_budget_days_remaining_mid_month():
    b = _budget()
    ref = datetime(2026, 6, 16, 12, 0, 0, tzinfo=timezone.utc)
    assert b.days_remaining(ref=ref) == 15


def test_budget_days_remaining_after_period_is_zero():
    b = _budget()
    ref = datetime(2026, 7, 5, tzinfo=timezone.utc)
    assert b.days_remaining(ref=ref) == 0


def test_budget_remaining_per_day_after_period_is_zero():
    b = _budget(income=22000, saving=7000, expense=5000)
    ref = datetime(2026, 7, 5, tzinfo=timezone.utc)
    assert b.remaining_per_day(ref=ref) == 0.0


def test_budget_remaining_per_day_uses_wallet_balance():
    b = _budget(income=22000, saving=7000, expense=5000)  # wallet 10000
    ref = datetime(2026, 6, 1, tzinfo=timezone.utc)
    assert b.remaining_per_day(ref=ref) == pytest.approx(10000 / 30)


def test_budget_max_daily_plan_caps_per_day():
    b = _budget(income=30000, max_daily_plan=500)  # raw 30000/30 = 1000
    ref = datetime(2026, 6, 1, tzinfo=timezone.utc)
    assert b.remaining_per_day(ref=ref) == pytest.approx(500.0)


def test_budget_max_daily_plan_above_has_no_effect():
    b = _budget(income=30000, max_daily_plan=5000)
    ref = datetime(2026, 6, 1, tzinfo=timezone.utc)
    assert b.remaining_per_day(ref=ref) == pytest.approx(1000.0)


def test_budget_available_for_daily_subtracts_lump():
    b = _budget(income=22000, saving=7000, lump=3000)
    assert b.available_for_daily == 12000.0


def test_budget_withdrawal_moves_savings_back_to_wallet():
    b = _budget(income=10000, saving=4000, withdrawal=1500)
    assert b.wallet_balance == 7500.0   # 10000 - 4000 + 1500
    assert b.savings_balance == 2500.0  # 4000 - 1500


def test_build_cycle_budget_pulls_lump_total_from_db(conn, chat, monkeypatch):
    from wallet.domain import budget as budget_mod
    food, _, salary, _ = _make_categories(conn, chat)
    clothing = category_repo.create(conn, chat, "Одежда", "expense")
    monkeypatch.setattr(
        budget_mod, "cycle_bounds_utc",
        lambda tz, pay_day: (
            datetime(2026, 6, 1, tzinfo=timezone.utc),
            datetime(2026, 7, 1, tzinfo=timezone.utc),
        ),
    )
    when = datetime(2026, 6, 10, tzinfo=timezone.utc)
    transaction_repo.create(conn, chat_id=chat, category_id=salary.id,
                            amount=15000, kind="income", source="manual", occurred_at=when)
    transaction_repo.create(conn, chat_id=chat, category_id=food.id,
                            amount=400, kind="expense", source="manual", occurred_at=when)
    transaction_repo.create(conn, chat_id=chat, category_id=clothing.id,
                            amount=3000, kind="expense", source="manual", occurred_at=when,
                            is_lump_sum=True)

    b = build_cycle_budget(conn, chat, "Europe/Kyiv", None)
    assert b.income_total == 15000.0
    assert b.expense_total == 3400.0
    assert b.lump_total == 3000.0
    assert b.available_for_daily == 12000.0
    assert b.wallet_balance == 11600.0


def test_build_cycle_budget_reads_from_db(conn, chat, monkeypatch):
    from wallet.domain import budget as budget_mod
    food, _, salary, savings = _make_categories(conn, chat)
    monkeypatch.setattr(
        budget_mod, "cycle_bounds_utc",
        lambda tz, pay_day: (
            datetime(2026, 6, 1, tzinfo=timezone.utc),
            datetime(2026, 7, 1, tzinfo=timezone.utc),
        ),
    )
    when = datetime(2026, 6, 10, tzinfo=timezone.utc)
    transaction_repo.create(conn, chat_id=chat, category_id=salary.id,
                            amount=22000, kind="income", source="manual", occurred_at=when)
    transaction_repo.create(conn, chat_id=chat, category_id=savings.id,
                            amount=7000, kind="saving", source="manual", occurred_at=when)
    transaction_repo.create(conn, chat_id=chat, category_id=food.id,
                            amount=500, kind="expense", source="manual", occurred_at=when)

    b = build_cycle_budget(conn, chat, "Europe/Kyiv", None)
    assert b.income_total == 22000.0
    assert b.saving_total == 7000.0
    assert b.expense_total == 500.0
    assert b.available == 15000.0
    assert b.remaining == 14500.0
    assert b.wallet_balance == 14500.0
    assert b.savings_balance == 7000.0


def test_build_cycle_budget_withdrawal_moves_money(conn, chat, monkeypatch):
    from wallet.domain import budget as budget_mod
    _, _, salary, savings = _make_categories(conn, chat)
    wd = category_repo.create(conn, chat, "Возврат из накоплений", "withdrawal")
    monkeypatch.setattr(
        budget_mod, "cycle_bounds_utc",
        lambda tz, pay_day: (
            datetime(2026, 6, 1, tzinfo=timezone.utc),
            datetime(2026, 7, 1, tzinfo=timezone.utc),
        ),
    )
    when = datetime(2026, 6, 10, tzinfo=timezone.utc)
    transaction_repo.create(conn, chat_id=chat, category_id=salary.id,
                            amount=10000, kind="income", source="manual", occurred_at=when)
    transaction_repo.create(conn, chat_id=chat, category_id=savings.id,
                            amount=4000, kind="saving", source="manual", occurred_at=when)
    transaction_repo.create(conn, chat_id=chat, category_id=wd.id,
                            amount=1500, kind="withdrawal", source="manual", occurred_at=when)

    b = build_cycle_budget(conn, chat, "Europe/Kyiv", None)
    assert b.wallet_balance == 7500.0   # 10000 - 4000 + 1500
    assert b.savings_balance == 2500.0  # 4000 - 1500
    assert b.withdrawal_total == 1500.0


def test_set_pay_day_persists(conn, chat):
    chat_repo.set_pay_day(conn, chat, 15)
    refreshed = chat_repo.get_by_tg_id(conn, 1001)
    assert refreshed is not None
    assert refreshed.pay_day == 15

    chat_repo.set_pay_day(conn, chat, None)
    refreshed = chat_repo.get_by_tg_id(conn, 1001)
    assert refreshed.pay_day is None


def test_set_max_daily_plan_persists(conn, chat):
    chat_repo.set_max_daily_plan(conn, chat, 800)
    refreshed = chat_repo.get_by_tg_id(conn, 1001)
    assert refreshed is not None
    assert refreshed.max_daily_plan == 800.0

    chat_repo.set_max_daily_plan(conn, chat, None)
    refreshed = chat_repo.get_by_tg_id(conn, 1001)
    assert refreshed.max_daily_plan is None


def test_cycle_bounds_falls_back_to_month_when_pay_day_none():
    from wallet.infra.clock import cycle_bounds_utc, month_bounds_utc
    s1, e1 = cycle_bounds_utc("Europe/Kyiv", None)
    s2, e2 = month_bounds_utc("Europe/Kyiv")
    assert s1 == s2
    assert e1 == e2


def test_cycle_bounds_before_pay_day():
    from zoneinfo import ZoneInfo

    from wallet.infra.clock import cycle_bounds_utc
    tz = ZoneInfo("Europe/Kyiv")
    ref = datetime(2026, 6, 5, 12, 0, tzinfo=tz)
    s, e = cycle_bounds_utc("Europe/Kyiv", 15, ref=ref)
    assert s.astimezone(tz).date().isoformat() == "2026-05-15"
    assert e.astimezone(tz).date().isoformat() == "2026-06-15"


def test_cycle_bounds_after_pay_day():
    from zoneinfo import ZoneInfo

    from wallet.infra.clock import cycle_bounds_utc
    tz = ZoneInfo("Europe/Kyiv")
    ref = datetime(2026, 6, 20, 12, 0, tzinfo=tz)
    s, e = cycle_bounds_utc("Europe/Kyiv", 15, ref=ref)
    assert s.astimezone(tz).date().isoformat() == "2026-06-15"
    assert e.astimezone(tz).date().isoformat() == "2026-07-15"


def test_cycle_bounds_on_pay_day_starts_new_cycle():
    from zoneinfo import ZoneInfo

    from wallet.infra.clock import cycle_bounds_utc
    tz = ZoneInfo("Europe/Kyiv")
    ref = datetime(2026, 6, 15, 12, 0, tzinfo=tz)
    s, e = cycle_bounds_utc("Europe/Kyiv", 15, ref=ref)
    assert s.astimezone(tz).date().isoformat() == "2026-06-15"
    assert e.astimezone(tz).date().isoformat() == "2026-07-15"


def test_cycle_bounds_clamps_pay_day_31_in_february():
    from zoneinfo import ZoneInfo

    from wallet.infra.clock import cycle_bounds_utc
    tz = ZoneInfo("Europe/Kyiv")
    ref = datetime(2026, 2, 15, 12, 0, tzinfo=tz)
    s, e = cycle_bounds_utc("Europe/Kyiv", 31, ref=ref)
    assert s.astimezone(tz).date().isoformat() == "2026-01-31"
    assert e.astimezone(tz).date().isoformat() == "2026-02-28"


def test_cycle_bounds_payday_31_on_feb_28_starts_new_cycle():
    from zoneinfo import ZoneInfo

    from wallet.infra.clock import cycle_bounds_utc
    tz = ZoneInfo("Europe/Kyiv")
    ref = datetime(2026, 2, 28, 12, 0, tzinfo=tz)
    s, e = cycle_bounds_utc("Europe/Kyiv", 31, ref=ref)
    assert s.astimezone(tz).date().isoformat() == "2026-02-28"
    assert e.astimezone(tz).date().isoformat() == "2026-03-31"


def test_cycle_bounds_year_boundary():
    from zoneinfo import ZoneInfo

    from wallet.infra.clock import cycle_bounds_utc
    tz = ZoneInfo("Europe/Kyiv")
    ref = datetime(2027, 1, 1, 12, 0, tzinfo=tz)
    s, e = cycle_bounds_utc("Europe/Kyiv", 10, ref=ref)
    assert s.astimezone(tz).date().isoformat() == "2026-12-10"
    assert e.astimezone(tz).date().isoformat() == "2027-01-10"
