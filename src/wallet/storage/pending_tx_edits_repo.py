import sqlite3
from datetime import datetime, timedelta

from wallet.domain.models import PendingTxEdit, TxEditField
from wallet.infra.clock import now_utc


def create(
    conn: sqlite3.Connection,
    *,
    chat_id: int,
    prompt_msg_id: int,
    transaction_id: int,
    field: TxEditField,
    card_msg_id: int,
    list_page: int,
    list_sid: str | None = None,
) -> PendingTxEdit:
    created = now_utc().isoformat(timespec="seconds")
    with conn:
        conn.execute(
            """INSERT OR REPLACE INTO pending_tx_edits
               (chat_id, prompt_msg_id, transaction_id, field, card_msg_id,
                list_page, created_at, list_sid)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (chat_id, prompt_msg_id, transaction_id, field, card_msg_id,
             list_page, created, list_sid),
        )
    edit = get_by_prompt_msg(conn, chat_id, prompt_msg_id)
    assert edit is not None
    return edit


def get_by_prompt_msg(
    conn: sqlite3.Connection, chat_id: int, prompt_msg_id: int
) -> PendingTxEdit | None:
    row = conn.execute(
        "SELECT * FROM pending_tx_edits WHERE chat_id = ? AND prompt_msg_id = ?",
        (chat_id, prompt_msg_id),
    ).fetchone()
    return _row_to_edit(row) if row else None


def delete(conn: sqlite3.Connection, chat_id: int, prompt_msg_id: int) -> bool:
    with conn:
        cur = conn.execute(
            "DELETE FROM pending_tx_edits WHERE chat_id = ? AND prompt_msg_id = ?",
            (chat_id, prompt_msg_id),
        )
    return cur.rowcount > 0


def cleanup_stale(conn: sqlite3.Connection, hours: int) -> int:
    cutoff = (now_utc() - timedelta(hours=hours)).isoformat(timespec="seconds")
    with conn:
        cur = conn.execute(
            "DELETE FROM pending_tx_edits WHERE created_at < ?", (cutoff,)
        )
    return cur.rowcount


def _row_to_edit(row: sqlite3.Row) -> PendingTxEdit:
    return PendingTxEdit(
        chat_id=row["chat_id"],
        prompt_msg_id=row["prompt_msg_id"],
        transaction_id=row["transaction_id"],
        field=row["field"],
        card_msg_id=row["card_msg_id"],
        list_page=row["list_page"],
        created_at=datetime.fromisoformat(row["created_at"]),
        list_sid=row["list_sid"] if "list_sid" in row.keys() else None,
    )
