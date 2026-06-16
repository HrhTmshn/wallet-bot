import json
import sqlite3
from datetime import datetime, timedelta

from wallet.domain.models import SearchSession, TransactionFilter
from wallet.infra.clock import now_utc


def _filter_to_json(flt: TransactionFilter) -> str:
    return json.dumps(
        {
            "note_keywords": flt.note_keywords,
            "amount_min": flt.amount_min,
            "amount_max": flt.amount_max,
            "date_start": flt.date_start.isoformat() if flt.date_start else None,
            "date_end": flt.date_end.isoformat() if flt.date_end else None,
            "category_name": flt.category_name,
            "kind": flt.kind,
        }
    )


def _filter_from_json(raw: str) -> TransactionFilter:
    d = json.loads(raw)
    return TransactionFilter(
        note_keywords=d.get("note_keywords") or [],
        amount_min=d.get("amount_min"),
        amount_max=d.get("amount_max"),
        date_start=datetime.fromisoformat(d["date_start"]) if d.get("date_start") else None,
        date_end=datetime.fromisoformat(d["date_end"]) if d.get("date_end") else None,
        category_name=d.get("category_name"),
        kind=d.get("kind"),
    )


def create_session(
    conn: sqlite3.Connection,
    *,
    chat_id: int,
    sid: str,
    flt: TransactionFilter,
    header: str,
) -> None:
    created = now_utc().isoformat(timespec="seconds")
    with conn:
        conn.execute(
            """INSERT OR REPLACE INTO search_sessions
               (chat_id, sid, filter_json, header, created_at)
               VALUES (?, ?, ?, ?, ?)""",
            (chat_id, sid, _filter_to_json(flt), header, created),
        )


def get_session(
    conn: sqlite3.Connection, chat_id: int, sid: str
) -> SearchSession | None:
    row = conn.execute(
        "SELECT * FROM search_sessions WHERE chat_id = ? AND sid = ?",
        (chat_id, sid),
    ).fetchone()
    if row is None:
        return None
    return SearchSession(
        chat_id=row["chat_id"],
        sid=row["sid"],
        filter=_filter_from_json(row["filter_json"]),
        header=row["header"],
        created_at=datetime.fromisoformat(row["created_at"]),
    )


def cleanup_sessions(conn: sqlite3.Connection, hours: int) -> int:
    cutoff = (now_utc() - timedelta(hours=hours)).isoformat(timespec="seconds")
    with conn:
        cur = conn.execute(
            "DELETE FROM search_sessions WHERE created_at < ?", (cutoff,)
        )
    return cur.rowcount


def create_pending(
    conn: sqlite3.Connection, *, chat_id: int, prompt_msg_id: int
) -> None:
    created = now_utc().isoformat(timespec="seconds")
    with conn:
        conn.execute(
            """INSERT OR REPLACE INTO pending_searches
               (chat_id, prompt_msg_id, created_at)
               VALUES (?, ?, ?)""",
            (chat_id, prompt_msg_id, created),
        )


def find_pending(
    conn: sqlite3.Connection, chat_id: int, prompt_msg_id: int
) -> bool:
    row = conn.execute(
        "SELECT 1 FROM pending_searches WHERE chat_id = ? AND prompt_msg_id = ?",
        (chat_id, prompt_msg_id),
    ).fetchone()
    return row is not None


def delete_pending(
    conn: sqlite3.Connection, chat_id: int, prompt_msg_id: int
) -> bool:
    with conn:
        cur = conn.execute(
            "DELETE FROM pending_searches WHERE chat_id = ? AND prompt_msg_id = ?",
            (chat_id, prompt_msg_id),
        )
    return cur.rowcount > 0


def cleanup_pending(conn: sqlite3.Connection, hours: int) -> int:
    cutoff = (now_utc() - timedelta(hours=hours)).isoformat(timespec="seconds")
    with conn:
        cur = conn.execute(
            "DELETE FROM pending_searches WHERE created_at < ?", (cutoff,)
        )
    return cur.rowcount
