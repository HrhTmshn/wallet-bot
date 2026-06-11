import sqlite3
from datetime import datetime, timezone

import pytest

from wallet.domain.budget import (
    check_conservation,
    kind_delta,
    max_editable_amount,
)
from wallet.storage import category_repo, chat_repo, transaction_repo
from wallet.storage.db import migrations_dir, run_migrations

WHEN = datetime(2026, 6, 3, 12, 0, tzinfo=timezone.utc)
TZ = "Europe/Kyiv"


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


_CATS = {
    "income": "Зарплата",
    "expense": "Еда",
    "saving": "Накопления",
    "withdrawal": "Возврат из накоплений",
}


def _seed(conn, chat_id, kind, amount):
    cat = category_repo.create(conn, chat_id, _CATS[kind], kind)
    transaction_repo.create(
        conn, chat_id=chat_id, category_id=cat.id, amount=amount,
        kind=kind, source="manual", occurred_at=WHEN,
    )


def _check(conn, chat_id, items, replace=None):
    return check_conservation(conn, chat_id, TZ, None, items, replace=replace)


def test_kind_delta_values():
    assert kind_delta("income", 10) == (10, 0)
    assert kind_delta("expense", 10) == (-10, 0)
    assert kind_delta("saving", 10) == (-10, 10)
    assert kind_delta("withdrawal", 10) == (10, -10)


def test_expense_within_wallet_ok(conn, chat):
    _seed(conn, chat, "income", 100)
    assert _check(conn, chat, [("expense", 50)]).ok


def test_expense_exact_boundary_ok(conn, chat):
    _seed(conn, chat, "income", 100)
    check = _check(conn, chat, [("expense", 100)])
    assert check.ok
    assert check.wallet_after == pytest.approx(0.0)


def test_expense_over_wallet_blocked(conn, chat):
    _seed(conn, chat, "income", 100)
    check = _check(conn, chat, [("expense", 150)])
    assert not check.ok
    assert check.violated == "wallet"
    assert check.wallet_base == pytest.approx(100.0)


def test_income_never_blocks(conn, chat):
    # Пустой чат, баланс 0 — доход всегда проходит.
    assert _check(conn, chat, [("income", 99999)]).ok


def test_saving_over_wallet_blocked(conn, chat):
    _seed(conn, chat, "income", 100)
    check = _check(conn, chat, [("saving", 150)])
    assert not check.ok
    assert check.violated == "wallet"


def test_withdrawal_within_savings_ok(conn, chat):
    _seed(conn, chat, "income", 200)
    _seed(conn, chat, "saving", 100)  # wallet 100, savings 100
    check = _check(conn, chat, [("withdrawal", 100)])
    assert check.ok
    assert check.savings_after == pytest.approx(0.0)


def test_withdrawal_over_savings_blocked(conn, chat):
    _seed(conn, chat, "income", 200)
    _seed(conn, chat, "saving", 100)
    check = _check(conn, chat, [("withdrawal", 150)])
    assert not check.ok
    assert check.violated == "savings"
    assert check.savings_base == pytest.approx(100.0)


def test_multi_item_combined_blocks(conn, chat):
    _seed(conn, chat, "income", 100)
    # Каждая позиция < кошелька, но сумма > → блок (весь чек целиком).
    check = _check(conn, chat, [("expense", 60), ("expense", 60)])
    assert not check.ok
    assert check.violated == "wallet"


def test_multi_item_combined_within_wallet_ok(conn, chat):
    _seed(conn, chat, "income", 100)
    assert _check(conn, chat, [("expense", 50), ("expense", 50)]).ok


def test_edit_increase_expense_over_base_blocked(conn, chat):
    # Кошелёк 5300, редактируемый расход был 25 → потолок 5325.
    _seed(conn, chat, "income", 5325)
    _seed(conn, chat, "expense", 25)
    check = _check(conn, chat, [("expense", 6000)], replace=("expense", 25))
    assert not check.ok
    assert check.wallet_base == pytest.approx(5325.0)


def test_edit_at_ceiling_ok(conn, chat):
    _seed(conn, chat, "income", 5325)
    _seed(conn, chat, "expense", 25)
    check = _check(conn, chat, [("expense", 5325)], replace=("expense", 25))
    assert check.ok
    assert check.wallet_after == pytest.approx(0.0)


def test_edit_lower_saving_into_negative_savings_blocked(conn, chat):
    # income 1000 → saving 500 (savings 500) → withdrawal 400 (savings 100).
    _seed(conn, chat, "income", 1000)
    _seed(conn, chat, "saving", 500)
    _seed(conn, chat, "withdrawal", 400)
    # Понизить ту saving до 50 → Σsaving 50 − Σwithdrawal 400 = −350.
    check = _check(conn, chat, [("saving", 50)], replace=("saving", 500))
    assert not check.ok
    assert check.violated == "savings"


def test_edit_change_kind_income_to_expense_blocked(conn, chat):
    _seed(conn, chat, "income", 100)
    # Сменить тот доход на расход: кошелёк 100 − 100(убрать доход) − 100(расход).
    check = _check(conn, chat, [("expense", 100)], replace=("income", 100))
    assert not check.ok
    assert check.violated == "wallet"


def test_eps_boundary_not_false_blocked(conn, chat):
    _seed(conn, chat, "income", 100)
    # Микро-перебор в пределах EPS не должен блокировать.
    assert _check(conn, chat, [("expense", 100.004)]).ok


def _seed_legacy_negative_savings(conn, chat_id):
    # Воспроизводит «засоренный» чат: вывели больше, чем накопили (данные из
    # эпохи до валидации). WALLET=6570, SAVINGS=-4400.
    _seed(conn, chat_id, "income", 3000)
    _seed(conn, chat_id, "expense", 830)
    _seed(conn, chat_id, "saving", 1000)
    _seed(conn, chat_id, "withdrawal", 5400)


def test_expense_not_blocked_by_preexisting_negative_savings(conn, chat):
    _seed_legacy_negative_savings(conn, chat)  # wallet 6570, savings -4400
    # Расход в пределах кошелька не должен спотыкаться о минусовую копилку.
    check = _check(conn, chat, [("expense", 500)])
    assert check.ok
    assert check.savings_after == pytest.approx(-4400.0)  # копилка не тронута


def test_expense_over_wallet_blames_wallet_not_savings(conn, chat):
    _seed_legacy_negative_savings(conn, chat)
    check = _check(conn, chat, [("expense", 7000)])
    assert not check.ok
    assert check.violated == "wallet"  # не "savings", хотя копилка тоже < 0


def test_withdrawal_worsening_negative_savings_blocked(conn, chat):
    _seed_legacy_negative_savings(conn, chat)
    check = _check(conn, chat, [("withdrawal", 100)])
    assert not check.ok
    assert check.violated == "savings"


def test_saving_recovering_negative_savings_allowed(conn, chat):
    _seed_legacy_negative_savings(conn, chat)
    # Накопление улучшает копилку и в пределах кошелька → не блокируем.
    check = _check(conn, chat, [("saving", 200)])
    assert check.ok
    assert check.savings_after == pytest.approx(-4200.0)


def test_max_editable_amount_per_kind():
    assert max_editable_amount(5325, 0, "expense") == 5325
    assert max_editable_amount(5325, 0, "saving") == 5325
    assert max_editable_amount(0, 700, "withdrawal") == 700
    assert max_editable_amount(5325, 700, "income") is None


def test_max_editable_amount_floors_at_zero():
    assert max_editable_amount(-50, 0, "expense") == 0.0
