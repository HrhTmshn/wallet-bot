import sqlite3
from datetime import datetime

from wallet.domain.models import Transaction, TransactionKind, TransactionSource
from wallet.infra.clock import now_utc


def create(
    conn: sqlite3.Connection,
    *,
    chat_id: int,
    category_id: int,
    amount: float,
    kind: TransactionKind,
    source: TransactionSource,
    occurred_at: datetime | None = None,
    raw_input: str | None = None,
    ai_confidence: float | None = None,
    added_by_tg_user_id: int | None = None,
) -> Transaction:
    when = (occurred_at or now_utc()).isoformat(timespec="seconds")
    created = now_utc().isoformat(timespec="seconds")
    with conn:
        cur = conn.execute(
            """INSERT INTO transactions
               (chat_id, category_id, amount, kind, occurred_at, source,
                raw_input, ai_confidence, added_by_tg_user_id, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                chat_id, category_id, amount, kind, when, source,
                raw_input, ai_confidence, added_by_tg_user_id, created,
            ),
        )
    tx = get_by_id(conn, cur.lastrowid)
    assert tx is not None
    return tx


def get_by_id(conn: sqlite3.Connection, transaction_id: int) -> Transaction | None:
    row = conn.execute(
        "SELECT * FROM transactions WHERE id = ?", (transaction_id,)
    ).fetchone()
    return _row_to_transaction(row) if row else None


def list_in_period(
    conn: sqlite3.Connection,
    chat_id: int,
    start_utc: datetime,
    end_utc: datetime,
    *,
    kind: TransactionKind | None = None,
) -> list[Transaction]:
    sql = (
        "SELECT * FROM transactions "
        "WHERE chat_id = ? AND occurred_at >= ? AND occurred_at < ?"
    )
    params: list = [chat_id, start_utc.isoformat(timespec="seconds"), end_utc.isoformat(timespec="seconds")]
    if kind is not None:
        sql += " AND kind = ?"
        params.append(kind)
    sql += " ORDER BY occurred_at"
    rows = conn.execute(sql, params).fetchall()
    return [_row_to_transaction(r) for r in rows]


def _row_to_transaction(row: sqlite3.Row) -> Transaction:
    return Transaction(
        id=row["id"],
        chat_id=row["chat_id"],
        category_id=row["category_id"],
        amount=row["amount"],
        kind=row["kind"],
        occurred_at=datetime.fromisoformat(row["occurred_at"]),
        source=row["source"],
        raw_input=row["raw_input"],
        ai_confidence=row["ai_confidence"],
        added_by_tg_user_id=row["added_by_tg_user_id"],
        created_at=datetime.fromisoformat(row["created_at"]),
    )
