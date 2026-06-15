import sqlite3
from datetime import datetime

from wallet.domain.models import Chat, ChatKind, ChatStatus
from wallet.infra.clock import now_utc


def get_by_tg_id(conn: sqlite3.Connection, telegram_chat_id: int) -> Chat | None:
    row = conn.execute(
        "SELECT * FROM chats WHERE telegram_chat_id = ?", (telegram_chat_id,)
    ).fetchone()
    return _row_to_chat(row) if row else None


def get_by_id(conn: sqlite3.Connection, chat_id: int) -> Chat | None:
    row = conn.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()
    return _row_to_chat(row) if row else None


def create_pending(
    conn: sqlite3.Connection,
    telegram_chat_id: int,
    kind: ChatKind,
    title: str | None,
) -> Chat:
    now = now_utc().isoformat(timespec="seconds")
    with conn:
        conn.execute(
            """INSERT INTO chats (telegram_chat_id, kind, title, status, created_at)
               VALUES (?, ?, ?, 'pending', ?)""",
            (telegram_chat_id, kind, title, now),
        )
    chat = get_by_tg_id(conn, telegram_chat_id)
    assert chat is not None
    return chat


def ensure_admin_chat(
    conn: sqlite3.Connection, telegram_chat_id: int, title: str | None
) -> Chat:
    existing = get_by_tg_id(conn, telegram_chat_id)
    now = now_utc().isoformat(timespec="seconds")
    if existing is None:
        with conn:
            conn.execute(
                """INSERT INTO chats (telegram_chat_id, kind, title, status, created_at, approved_at)
                   VALUES (?, 'private', ?, 'active', ?, ?)""",
                (telegram_chat_id, title, now, now),
            )
    elif existing.status != "active":
        with conn:
            conn.execute(
                """UPDATE chats SET status = 'active', approved_at = ?
                   WHERE telegram_chat_id = ?""",
                (now, telegram_chat_id),
            )
    chat = get_by_tg_id(conn, telegram_chat_id)
    assert chat is not None
    return chat


def set_status(
    conn: sqlite3.Connection, telegram_chat_id: int, status: ChatStatus
) -> Chat | None:
    now = now_utc().isoformat(timespec="seconds") if status == "active" else None
    with conn:
        conn.execute(
            """UPDATE chats SET status = ?, approved_at = COALESCE(?, approved_at)
               WHERE telegram_chat_id = ?""",
            (status, now, telegram_chat_id),
        )
    return get_by_tg_id(conn, telegram_chat_id)


def update_title(conn: sqlite3.Connection, telegram_chat_id: int, title: str | None) -> None:
    if title is None:
        return
    with conn:
        conn.execute(
            "UPDATE chats SET title = ? WHERE telegram_chat_id = ? AND (title IS NULL OR title != ?)",
            (title, telegram_chat_id, title),
        )


def list_all(conn: sqlite3.Connection) -> list[Chat]:
    rows = conn.execute("SELECT * FROM chats ORDER BY created_at DESC").fetchall()
    return [_row_to_chat(r) for r in rows]


def list_by_status(conn: sqlite3.Connection, status: ChatStatus) -> list[Chat]:
    rows = conn.execute(
        "SELECT * FROM chats WHERE status = ? ORDER BY created_at DESC", (status,)
    ).fetchall()
    return [_row_to_chat(r) for r in rows]


def set_pay_day(
    conn: sqlite3.Connection, chat_id: int, pay_day: int | None
) -> Chat | None:
    with conn:
        conn.execute("UPDATE chats SET pay_day = ? WHERE id = ?", (pay_day, chat_id))
    row = conn.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()
    return _row_to_chat(row) if row else None


def set_max_daily_plan(
    conn: sqlite3.Connection, chat_id: int, value: float | None
) -> Chat | None:
    with conn:
        conn.execute("UPDATE chats SET max_daily_plan = ? WHERE id = ?", (value, chat_id))
    row = conn.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()
    return _row_to_chat(row) if row else None


def set_hide_amounts(
    conn: sqlite3.Connection, chat_id: int, value: bool
) -> Chat | None:
    with conn:
        conn.execute(
            "UPDATE chats SET hide_amounts = ? WHERE id = ?", (1 if value else 0, chat_id)
        )
    row = conn.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()
    return _row_to_chat(row) if row else None


def set_silent(
    conn: sqlite3.Connection, chat_id: int, value: bool
) -> Chat | None:
    with conn:
        conn.execute(
            "UPDATE chats SET silent = ? WHERE id = ?", (1 if value else 0, chat_id)
        )
    row = conn.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()
    return _row_to_chat(row) if row else None


def set_hide_savings(
    conn: sqlite3.Connection, chat_id: int, value: bool
) -> Chat | None:
    with conn:
        conn.execute(
            "UPDATE chats SET hide_savings = ? WHERE id = ?", (1 if value else 0, chat_id)
        )
    row = conn.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()
    return _row_to_chat(row) if row else None


def set_chart_theme(conn: sqlite3.Connection, chat_id: int, theme: str) -> Chat | None:
    with conn:
        conn.execute("UPDATE chats SET chart_theme = ? WHERE id = ?", (theme, chat_id))
    row = conn.execute("SELECT * FROM chats WHERE id = ?", (chat_id,)).fetchone()
    return _row_to_chat(row) if row else None


def delete_by_tg_id(conn: sqlite3.Connection, telegram_chat_id: int) -> bool:
    with conn:
        cur = conn.execute(
            "DELETE FROM chats WHERE telegram_chat_id = ?", (telegram_chat_id,)
        )
    return cur.rowcount > 0


def _row_to_chat(row: sqlite3.Row) -> Chat:
    return Chat(
        id=row["id"],
        telegram_chat_id=row["telegram_chat_id"],
        kind=row["kind"],
        title=row["title"],
        status=row["status"],
        currency=row["currency"],
        timezone=row["timezone"],
        created_at=datetime.fromisoformat(row["created_at"]),
        approved_at=datetime.fromisoformat(row["approved_at"]) if row["approved_at"] else None,
        pay_day=row["pay_day"] if "pay_day" in row.keys() else None,
        max_daily_plan=row["max_daily_plan"] if "max_daily_plan" in row.keys() else None,
        hide_amounts=bool(row["hide_amounts"]) if "hide_amounts" in row.keys() else False,
        silent=bool(row["silent"]) if "silent" in row.keys() else False,
        hide_savings=bool(row["hide_savings"]) if "hide_savings" in row.keys() else False,
        chart_theme=row["chart_theme"] if "chart_theme" in row.keys() else "light",
    )
