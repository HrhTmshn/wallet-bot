import sqlite3
from datetime import datetime

from wallet.domain.models import TelegramUser
from wallet.infra.clock import now_utc


def get(conn: sqlite3.Connection, telegram_user_id: int) -> TelegramUser | None:
    row = conn.execute(
        "SELECT * FROM telegram_users WHERE telegram_user_id = ?", (telegram_user_id,)
    ).fetchone()
    return _row_to_user(row) if row else None


def upsert(
    conn: sqlite3.Connection,
    telegram_user_id: int,
    username: str | None,
    first_name: str | None,
    last_name: str | None,
) -> TelegramUser:
    now = now_utc().isoformat(timespec="seconds")
    with conn:
        conn.execute(
            """
            INSERT INTO telegram_users (telegram_user_id, username, first_name, last_name, first_seen_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(telegram_user_id) DO UPDATE SET
                username = excluded.username,
                first_name = excluded.first_name,
                last_name = excluded.last_name
            """,
            (telegram_user_id, username, first_name, last_name, now),
        )
    user = get(conn, telegram_user_id)
    assert user is not None
    return user


def _row_to_user(row: sqlite3.Row) -> TelegramUser:
    return TelegramUser(
        telegram_user_id=row["telegram_user_id"],
        username=row["username"],
        first_name=row["first_name"],
        last_name=row["last_name"],
        first_seen_at=datetime.fromisoformat(row["first_seen_at"]),
    )
