import sqlite3
from datetime import datetime, timezone

from wallet.ai.schemas import ParsedTransaction
from wallet.domain.budget import MonthBudget
from wallet.domain.models import Transaction
from wallet.storage import chat_repo
from wallet.storage.db import migrations_dir, run_migrations
from wallet.telegram.format import NBSP, esc, hide_money
from wallet.telegram.routers.reports import _render_budget_block
from wallet.telegram.routers.text import _build_preview_view, _render_preview_text
from wallet.telegram.routers.transactions import _render_add_confirm
from wallet.telegram.routers.tx_edit import _render_row

WHEN = datetime(2026, 6, 3, 12, 0, tzinfo=timezone.utc)


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    run_migrations(c, migrations_dir())
    return c


def test_migrations_reach_v10():
    conn = _conn()
    version = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
    assert version >= 10


def test_hide_amounts_defaults_false_and_persists():
    conn = _conn()
    ch = chat_repo.create_pending(conn, 555, "private", "T")
    chat_repo.set_status(conn, ch.id, "active")
    assert chat_repo.get_by_tg_id(conn, 555).hide_amounts is False

    updated = chat_repo.set_hide_amounts(conn, ch.id, True)
    assert updated.hide_amounts is True
    assert chat_repo.get_by_tg_id(conn, 555).hide_amounts is True

    chat_repo.set_hide_amounts(conn, ch.id, False)
    assert chat_repo.get_by_tg_id(conn, 555).hide_amounts is False


def test_hide_money_wraps_only_when_hidden():
    assert hide_money("76.00 UAH", False) == "76.00 UAH"
    assert hide_money("76.00 UAH", True) == "<tg-spoiler>76.00 UAH</tg-spoiler>"


def test_esc_escapes_html_specials():
    assert esc("A & B <x>") == "A &amp; B &lt;x&gt;"


def _budget() -> MonthBudget:
    return MonthBudget(
        period_start_utc=datetime(2026, 6, 1, tzinfo=timezone.utc),
        period_end_utc=datetime(2030, 1, 1, tzinfo=timezone.utc),
        income_total=22000.0,
        saving_total=7000.0,
        expense_total=500.0,
        wallet_balance=14500.0,
        savings_balance=7000.0,
    )


def test_budget_block_spoilers_when_hidden():
    out = _render_budget_block(_budget(), "UAH", True)
    assert "<tg-spoiler>14500.00 UAH</tg-spoiler>" in out  # wallet figure wrapped (NBSP)
    assert "<tg-spoiler>7000.00 UAH</tg-spoiler>" in out   # savings figure wrapped


def test_budget_block_plain_when_not_hidden():
    out = _render_budget_block(_budget(), "UAH", False)
    assert "<tg-spoiler>" not in out
    assert f"14500.00{NBSP}UAH" in out


def _tx(amount: float) -> Transaction:
    return Transaction(
        id=1, chat_id=1, category_id=1, amount=amount, kind="expense",
        occurred_at=WHEN, source="manual", raw_input=None, ai_confidence=None,
        added_by_tg_user_id=None, created_at=WHEN,
    )


def _chat(hide: bool):
    conn = _conn()
    ch = chat_repo.create_pending(conn, 999, "private", "T")
    chat_repo.set_status(conn, ch.id, "active")
    return chat_repo.set_hide_amounts(conn, ch.id, hide)


def test_render_row_masks_amount_when_hidden():
    row = _render_row(_tx(123.45), "Еда", _chat(True))
    assert "•••" in row
    assert "123" not in row


def test_render_row_shows_amount_when_not_hidden():
    row = _render_row(_tx(123.45), "Еда", _chat(False))
    assert "123.45" in row
    assert "•••" not in row


def test_preview_text_escapes_category_and_spoilers_amount():
    item = ParsedTransaction(kind="expense", amount=76.0, category_name="A & <B>")
    out = _render_preview_text([item], "UAH", 0.9, hide=True)
    assert "A &amp; &lt;B&gt;" in out  # escaped, no raw < or &
    assert "<tg-spoiler>76.00 UAH</tg-spoiler>" in out


def _active(hide: bool):
    conn = _conn()
    ch = chat_repo.create_pending(conn, 1234, "private", "T")
    chat_repo.set_status(conn, ch.id, "active")
    return conn, chat_repo.set_hide_amounts(conn, ch.id, hide)


def test_ai_preview_shows_amount_even_when_hidden():
    # The record preview is always visible, even with /hide on (the user checks the parsing).
    conn, chat = _active(True)
    tx_dicts = [ParsedTransaction(kind="expense", amount=100.0, category_name="Еда").model_dump(mode="json")]
    text, _ = _build_preview_view(1, tx_dicts, 0.95, conn, chat)
    assert "<tg-spoiler>" not in text
    assert "100.00" in text


def test_add_confirm_shows_amount_even_when_hidden():
    conn, chat = _active(True)
    data = {"kind": "expense", "category_name": "Еда", "currency": "UAH"}
    text, _ = _render_add_confirm(data, 100.0, False, chat, conn)
    assert "<tg-spoiler>" not in text
    assert "100.00" in text
