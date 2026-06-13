import sqlite3
from datetime import datetime, timezone

from wallet.domain.budget import MonthBudget
from wallet.storage import category_repo, chat_repo, transaction_repo
from wallet.storage.db import migrations_dir, run_migrations
from wallet.telegram.routers.reports import (
    _render_budget_block,
    _render_period_overview,
    _render_savings_block,
)


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    run_migrations(c, migrations_dir())
    return c


def _budget(**over) -> MonthBudget:
    base = dict(
        period_start_utc=datetime(2026, 6, 1, tzinfo=timezone.utc),
        period_end_utc=datetime(2030, 1, 1, tzinfo=timezone.utc),
        income_total=10000.0,
        saving_total=4000.0,
        expense_total=4950.0,
        lump_total=4000.0,
        withdrawal_total=2000.0,
        wallet_balance=3050.0,
        savings_balance=2000.0,
    )
    base.update(over)
    return MonthBudget(**base)


def test_migrations_reach_v12():
    conn = _conn()
    version = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
    assert version >= 12


def test_hide_savings_defaults_false_and_persists():
    conn = _conn()
    ch = chat_repo.create_pending(conn, 300, "private", "T")
    chat_repo.set_status(conn, 300, "active")
    assert chat_repo.get_by_tg_id(conn, 300).hide_savings is False
    chat_repo.set_hide_savings(conn, ch.id, True)
    assert chat_repo.get_by_tg_id(conn, 300).hide_savings is True
    chat_repo.set_hide_savings(conn, ch.id, False)
    assert chat_repo.get_by_tg_id(conn, 300).hide_savings is False


def test_budget_block_hides_savings_when_off():
    shown = _render_budget_block(_budget(), "UAH", False, show_savings=True)
    hidden = _render_budget_block(_budget(), "UAH", False, show_savings=False)
    # balance line
    assert "🐷 Накоплено:" in shown
    assert "🐷 Накоплено:" not in hidden
    # per-cycle Копилка breakdown (show_breakdown defaults True)
    assert "• Копилка:" in shown
    assert "• Копилка:" not in hidden
    # wallet + income untouched either way
    assert "💰 Кошелёк:" in hidden
    assert "• Доход:" in hidden


def _overview_chat(*, hide_savings: bool):
    conn = _conn()
    chat_repo.create_pending(conn, 7100, "private", "T")
    chat_repo.set_status(conn, 7100, "active")
    chat = chat_repo.get_by_tg_id(conn, 7100)
    if hide_savings:
        chat = chat_repo.set_hide_savings(conn, chat.id, True)
    when = datetime(2026, 6, 10, 12, 0, tzinfo=timezone.utc)
    for name, kind, amt in [
        ("Зарплата", "income", 10000.0),
        ("Еда", "expense", 400.0),
        ("Накопления", "saving", 5000.0),
        ("Возврат из накоплений", "withdrawal", 2500.0),
    ]:
        cat = category_repo.create(conn, chat.id, name, kind)
        transaction_repo.create(
            conn, chat_id=chat.id, category_id=cat.id, amount=amt,
            kind=kind, source="manual", occurred_at=when,
        )
    return conn, chat


def test_period_overview_hides_savings():
    start = datetime(2026, 6, 1, tzinfo=timezone.utc)
    end = datetime(2026, 7, 1, tzinfo=timezone.utc)
    conn, chat = _overview_chat(hide_savings=False)
    assert "🐷 Копилка:" in _render_period_overview(conn, chat, start, end, "H")
    conn, chat = _overview_chat(hide_savings=True)
    out = _render_period_overview(conn, chat, start, end, "H")
    assert "🐷 Копилка:" not in out
    # income/expense still detailed
    assert "💰 Доходы:" in out
    assert "Еда" in out


def test_savings_block_renders_balance_and_cycle():
    out = _render_savings_block(_budget(), "UAH", False)
    assert "🐷 Накоплено всего:" in out
    assert "В этом цикле:" in out
    assert "Отложено:" in out
    assert "Возвращено:" in out


def test_savings_block_hides_zero_cycle_lines():
    out = _render_savings_block(
        _budget(saving_total=0.0, withdrawal_total=0.0, savings_balance=2000.0),
        "UAH", False,
    )
    assert "🐷 Накоплено всего:" in out
    assert "В этом цикле:" not in out


def test_savings_block_empty():
    out = _render_savings_block(
        _budget(saving_total=0.0, withdrawal_total=0.0, savings_balance=0.0),
        "UAH", False,
    )
    assert out == "🐷 Накоплений пока нет."
