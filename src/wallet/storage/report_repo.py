import sqlite3
from datetime import datetime

PERIODS = ("day", "week", "month")


def set_schedule(
    conn: sqlite3.Connection, chat_id: int, period: str, hour: int, minute: int
) -> None:
    with conn:
        conn.execute(
            """INSERT INTO report_schedule (chat_id, period, hour, minute, enabled)
               VALUES (?, ?, ?, ?, 1)
               ON CONFLICT(chat_id, period)
               DO UPDATE SET hour = excluded.hour, minute = excluded.minute, enabled = 1""",
            (chat_id, period, hour, minute),
        )


def disable(conn: sqlite3.Connection, chat_id: int, period: str) -> None:
    with conn:
        conn.execute(
            "DELETE FROM report_schedule WHERE chat_id = ? AND period = ?",
            (chat_id, period),
        )


def disable_all(conn: sqlite3.Connection, chat_id: int) -> None:
    with conn:
        conn.execute("DELETE FROM report_schedule WHERE chat_id = ?", (chat_id,))


def list_for_chat(conn: sqlite3.Connection, chat_id: int) -> list[tuple[str, int, int]]:
    rows = conn.execute(
        "SELECT period, hour, minute FROM report_schedule "
        "WHERE chat_id = ? AND enabled = 1 ORDER BY period",
        (chat_id,),
    ).fetchall()
    return [(r["period"], r["hour"], r["minute"]) for r in rows]


def all_enabled(conn: sqlite3.Connection) -> list[tuple[int, str, int, int]]:
    rows = conn.execute(
        "SELECT chat_id, period, hour, minute FROM report_schedule WHERE enabled = 1"
    ).fetchall()
    return [(r["chat_id"], r["period"], r["hour"], r["minute"]) for r in rows]


def get_last_sent(
    conn: sqlite3.Connection, chat_id: int, period: str
) -> datetime | None:
    row = conn.execute(
        "SELECT last_sent_at FROM report_sent_state WHERE chat_id = ? AND period = ?",
        (chat_id, period),
    ).fetchone()
    return datetime.fromisoformat(row["last_sent_at"]) if row else None


def set_last_sent(
    conn: sqlite3.Connection, chat_id: int, period: str, sent_at: datetime
) -> None:
    with conn:
        conn.execute(
            """INSERT INTO report_sent_state (chat_id, period, last_sent_at)
               VALUES (?, ?, ?)
               ON CONFLICT(chat_id, period)
               DO UPDATE SET last_sent_at = excluded.last_sent_at""",
            (chat_id, period, sent_at.isoformat(timespec="seconds")),
        )
