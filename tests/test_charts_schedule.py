import sqlite3
from datetime import datetime, timedelta, timezone

from wallet.ai.prompts import build_advice_prompt
from wallet.domain.models import Chat
from wallet.storage import report_repo
from wallet.storage.db import migrations_dir, run_migrations
from wallet.telegram.charts import period_bounds
from wallet.telegram.routers.reports import _parse_chart_args, _parse_hhmm
from wallet.telegram.scheduler import _should_fire


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    run_migrations(c, migrations_dir())
    return c


def _chat(**over) -> Chat:
    base = dict(
        id=1, telegram_chat_id=111, kind="private", title=None, status="active",
        currency="UAH", timezone="UTC",
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc), approved_at=None,
        pay_day=None,
    )
    base.update(over)
    return Chat(**base)


# ---------- migration & report_repo ----------

def test_migration_reaches_v13_and_tables():
    c = _conn()
    assert c.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] >= 13
    tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"report_schedule", "report_sent_state"} <= tables
    # new chart_theme column
    cols = {r[1] for r in c.execute("PRAGMA table_info(chats)")}
    assert "chart_theme" in cols


def test_report_repo_roundtrip():
    c = _conn()
    report_repo.set_schedule(c, 1, "month", 21, 0)
    report_repo.set_schedule(c, 1, "day", 22, 30)
    assert report_repo.list_for_chat(c, 1) == [("day", 22, 30), ("month", 21, 0)]
    assert (1, "month", 21, 0) in report_repo.all_enabled(c)

    # updating the same period doesn't create a duplicate
    report_repo.set_schedule(c, 1, "day", 9, 5)
    assert ("day", 9, 5) in report_repo.list_for_chat(c, 1)
    assert len(report_repo.list_for_chat(c, 1)) == 2

    report_repo.disable(c, 1, "day")
    assert [p for p, _, _ in report_repo.list_for_chat(c, 1)] == ["month"]
    report_repo.disable_all(c, 1)
    assert report_repo.list_for_chat(c, 1) == []


def test_report_repo_last_sent():
    c = _conn()
    assert report_repo.get_last_sent(c, 1, "day") is None
    ts = datetime(2026, 6, 15, 19, 0, tzinfo=timezone.utc)
    report_repo.set_last_sent(c, 1, "day", ts)
    assert report_repo.get_last_sent(c, 1, "day") == ts


# ---------- _should_fire ----------

def test_should_fire_daily():
    chat = _chat()
    before = datetime(2026, 6, 15, 21, 30, tzinfo=timezone.utc)
    after = datetime(2026, 6, 15, 22, 30, tzinfo=timezone.utc)
    assert _should_fire(chat, "day", 22, 0, before, None) == (False, 0)
    assert _should_fire(chat, "day", 22, 0, after, None) == (True, 0)
    # already sent today
    sent_today = datetime(2026, 6, 15, 22, 5, tzinfo=timezone.utc)
    assert _should_fire(chat, "day", 22, 0, after, sent_today) == (False, 0)
    # sent yesterday — allowed again
    sent_yest = datetime(2026, 6, 14, 22, 5, tzinfo=timezone.utc)
    assert _should_fire(chat, "day", 22, 0, after, sent_yest) == (True, 0)


def test_should_fire_weekly_only_monday():
    chat = _chat()
    base = datetime(2026, 6, 15, 22, 30, tzinfo=timezone.utc)
    monday = base - timedelta(days=base.weekday())
    tuesday = monday + timedelta(days=1)
    assert _should_fire(chat, "week", 22, 0, monday, None) == (True, 1)
    assert _should_fire(chat, "week", 22, 0, tuesday, None)[0] is False


def test_should_fire_monthly_only_payday():
    chat = _chat(pay_day=10)
    on_payday = datetime(2026, 6, 10, 22, 30, tzinfo=timezone.utc)
    other_day = datetime(2026, 6, 11, 22, 30, tzinfo=timezone.utc)
    assert _should_fire(chat, "month", 22, 0, on_payday, None) == (True, 1)
    assert _should_fire(chat, "month", 22, 0, other_day, None)[0] is False


# ---------- period_bounds offsets ----------

def test_period_bounds_day_offset():
    chat = _chat()
    d0s, d0e, _ = period_bounds(chat, "day", 0)
    d1s, d1e, _ = period_bounds(chat, "day", 1)
    assert d0s - d1s == timedelta(days=1)
    assert d0e - d1e == timedelta(days=1)


def test_period_bounds_week_offset():
    chat = _chat()
    w0s, _, _ = period_bounds(chat, "week", 0)
    w1s, _, _ = period_bounds(chat, "week", 1)
    assert w0s - w1s == timedelta(days=7)


def test_period_bounds_month_prev_is_contiguous():
    chat = _chat()  # calendar month (pay_day=None)
    m0s, _, _ = period_bounds(chat, "month", 0)
    _, m1e, _ = period_bounds(chat, "month", 1)
    assert m1e == m0s  # the previous month ends where the current one starts


# ---------- parsers ----------

def test_parse_chart_args():
    assert _parse_chart_args(None) == ("month", 0)
    assert _parse_chart_args("") == ("month", 0)
    assert _parse_chart_args("day") == ("day", 0)
    assert _parse_chart_args("week 1") == ("week", 1)
    assert _parse_chart_args("месяц 2") == ("month", 2)


def test_parse_hhmm():
    assert _parse_hhmm("21:00") == (21, 0)
    assert _parse_hhmm("9:5") == (9, 5)
    assert _parse_hhmm("25:00") is None
    assert _parse_hhmm("21:60") is None
    assert _parse_hhmm("21") is None
    assert _parse_hhmm("abc") is None


# ---------- advice payload period-awareness ----------

def test_advice_payload_day_has_no_income_line():
    out = build_advice_prompt(
        "15.06", "day", "UAH", spent_daily=100, spent_lump=0, days=1,
        notes_rows=[("Еда", "кофе", False, 1, 100)],
        wallet_balance=2000, daily_plan=250,
    )
    assert "Тип отчёта: день" in out
    assert "За цикл:" not in out  # a day report has no income-for-cycle line
    assert "дневной план" in out.lower()


def test_advice_payload_month_has_income_line():
    out = build_advice_prompt(
        "10.06 – 09.07", "month", "UAH", spent_daily=2663, spent_lump=1958, days=30,
        notes_rows=[("Развлечения", "лагерь", True, 1, 1500)],
        income=17700, saved=7400, available_daily=8342, wallet_balance=5679, daily_plan=227,
    )
    assert "Тип отчёта: месяц" in out
    assert "За цикл: доход 17700" in out
    assert "(разовая)" in out
