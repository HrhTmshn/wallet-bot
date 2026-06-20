import sqlite3


def get_order(conn: sqlite3.Connection, chat_id: int) -> list[str]:
    """Custom command order for the chat, or [] if it uses the default."""
    rows = conn.execute(
        "SELECT command FROM command_order WHERE chat_id = ? ORDER BY position",
        (chat_id,),
    ).fetchall()
    return [r["command"] for r in rows]


def save_order(conn: sqlite3.Connection, chat_id: int, names: list[str]) -> None:
    with conn:
        conn.execute("DELETE FROM command_order WHERE chat_id = ?", (chat_id,))
        conn.executemany(
            "INSERT INTO command_order (chat_id, command, position) VALUES (?, ?, ?)",
            [(chat_id, name, pos) for pos, name in enumerate(names, start=1)],
        )


def clear(conn: sqlite3.Connection, chat_id: int) -> None:
    with conn:
        conn.execute("DELETE FROM command_order WHERE chat_id = ?", (chat_id,))
