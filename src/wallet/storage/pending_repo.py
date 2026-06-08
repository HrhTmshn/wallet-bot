import sqlite3
from datetime import datetime, timedelta

from wallet.domain.models import PendingExtraction, TransactionSource
from wallet.infra.clock import now_utc


def create(
    conn: sqlite3.Connection,
    *,
    chat_id: int,
    raw_text: str,
    transactions_json: str,
    source: TransactionSource,
    confidence: float,
) -> PendingExtraction:
    created = now_utc().isoformat(timespec="seconds")
    with conn:
        cur = conn.execute(
            """INSERT INTO pending_extractions
               (chat_id, preview_msg_id, raw_text, transactions, source,
                confidence, created_at)
               VALUES (?, NULL, ?, ?, ?, ?, ?)""",
            (chat_id, raw_text, transactions_json, source, confidence, created),
        )
    row = get_by_id(conn, cur.lastrowid)
    assert row is not None
    return row


def get_by_id(conn: sqlite3.Connection, pending_id: int) -> PendingExtraction | None:
    row = conn.execute(
        "SELECT * FROM pending_extractions WHERE id = ?", (pending_id,)
    ).fetchone()
    return _row_to_pending(row) if row else None


def set_preview_msg_id(
    conn: sqlite3.Connection, pending_id: int, preview_msg_id: int
) -> None:
    with conn:
        conn.execute(
            "UPDATE pending_extractions SET preview_msg_id = ? WHERE id = ?",
            (preview_msg_id, pending_id),
        )


def update_transactions(
    conn: sqlite3.Connection, pending_id: int, transactions_json: str
) -> None:
    with conn:
        conn.execute(
            "UPDATE pending_extractions SET transactions = ? WHERE id = ?",
            (transactions_json, pending_id),
        )


def set_awaiting_new_cat(
    conn: sqlite3.Connection, pending_id: int, tx_idx: int | None
) -> None:
    with conn:
        conn.execute(
            "UPDATE pending_extractions SET awaiting_new_cat_for_idx = ? WHERE id = ?",
            (tx_idx, pending_id),
        )


def find_by_preview_msg_id(
    conn: sqlite3.Connection, chat_id: int, preview_msg_id: int
) -> PendingExtraction | None:
    row = conn.execute(
        "SELECT * FROM pending_extractions "
        "WHERE chat_id = ? AND preview_msg_id = ? "
        "ORDER BY id DESC LIMIT 1",
        (chat_id, preview_msg_id),
    ).fetchone()
    return _row_to_pending(row) if row else None


def delete(conn: sqlite3.Connection, pending_id: int) -> bool:
    with conn:
        cur = conn.execute(
            "DELETE FROM pending_extractions WHERE id = ?", (pending_id,)
        )
    return cur.rowcount > 0


def delete_older_than(conn: sqlite3.Connection, hours: int) -> int:
    cutoff = (now_utc() - timedelta(hours=hours)).isoformat(timespec="seconds")
    with conn:
        cur = conn.execute(
            "DELETE FROM pending_extractions WHERE created_at < ?", (cutoff,)
        )
    return cur.rowcount


def _row_to_pending(row: sqlite3.Row) -> PendingExtraction:
    awaiting = None
    if "awaiting_new_cat_for_idx" in row.keys():
        awaiting = row["awaiting_new_cat_for_idx"]
    return PendingExtraction(
        id=row["id"],
        chat_id=row["chat_id"],
        preview_msg_id=row["preview_msg_id"],
        raw_text=row["raw_text"],
        transactions_json=row["transactions"],
        source=row["source"],
        confidence=float(row["confidence"]),
        created_at=datetime.fromisoformat(row["created_at"]),
        awaiting_new_cat_for_idx=awaiting,
    )
