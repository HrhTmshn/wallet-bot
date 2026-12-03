import sqlite3
from datetime import datetime

from wallet.domain.models import Category, TransactionKind
from wallet.infra.clock import now_utc


def create(
    conn: sqlite3.Connection,
    chat_id: int,
    name: str,
    kind: TransactionKind,
) -> Category:
    now = now_utc().isoformat(timespec="seconds")
    with conn:
        cur = conn.execute(
            """INSERT INTO categories (chat_id, name, kind, created_at)
               VALUES (?, ?, ?, ?)""",
            (chat_id, name, kind, now),
        )
    cat = get_by_id(conn, cur.lastrowid)
    assert cat is not None
    return cat


def get_by_id(conn: sqlite3.Connection, category_id: int) -> Category | None:
    row = conn.execute(
        "SELECT * FROM categories WHERE id = ?", (category_id,)
    ).fetchone()
    return _row_to_category(row) if row else None


def get_by_name(
    conn: sqlite3.Connection, chat_id: int, name: str
) -> Category | None:
    row = conn.execute(
        "SELECT * FROM categories WHERE chat_id = ? AND name = ?",
        (chat_id, name),
    ).fetchone()
    return _row_to_category(row) if row else None


def list_for_chat(
    conn: sqlite3.Connection,
    chat_id: int,
    *,
    kind: TransactionKind | None = None,
    include_archived: bool = False,
) -> list[Category]:
    sql = "SELECT * FROM categories WHERE chat_id = ?"
    params: list = [chat_id]
    if kind is not None:
        sql += " AND kind = ?"
        params.append(kind)
    if not include_archived:
        sql += " AND is_archived = 0"
    sql += " ORDER BY name"
    rows = conn.execute(sql, params).fetchall()
    return [_row_to_category(r) for r in rows]


def list_nonempty_for_chat(
    conn: sqlite3.Connection, chat_id: int
) -> list[Category]:
    """Active categories that have at least one transaction.

    For the search AI: offering a category with no transactions is pointless
    (and harmful) — there's nothing to find in it, and the AI may pick the empty
    one instead of the one that actually holds the records.
    """
    rows = conn.execute(
        """SELECT c.* FROM categories c
           WHERE c.chat_id = ? AND c.is_archived = 0
             AND EXISTS (SELECT 1 FROM transactions t WHERE t.category_id = c.id)
           ORDER BY c.name""",
        (chat_id,),
    ).fetchall()
    return [_row_to_category(r) for r in rows]


def list_with_counts(
    conn: sqlite3.Connection, chat_id: int
) -> list[tuple[Category, int]]:
    """Active categories of a chat with the transaction count of each."""
    rows = conn.execute(
        """SELECT c.*, COUNT(t.id) AS tx_count
           FROM categories c
           LEFT JOIN transactions t ON t.category_id = c.id
           WHERE c.chat_id = ? AND c.is_archived = 0
           GROUP BY c.id
           ORDER BY c.kind, c.name""",
        (chat_id,),
    ).fetchall()
    return [(_row_to_category(r), r["tx_count"]) for r in rows]


def delete(conn: sqlite3.Connection, category_id: int) -> None:
    with conn:
        conn.execute("DELETE FROM categories WHERE id = ?", (category_id,))


def set_archived(
    conn: sqlite3.Connection, category_id: int, archived: bool
) -> Category | None:
    with conn:
        conn.execute(
            "UPDATE categories SET is_archived = ? WHERE id = ?",
            (1 if archived else 0, category_id),
        )
    return get_by_id(conn, category_id)


def rename(
    conn: sqlite3.Connection, category_id: int, new_name: str
) -> Category | None:
    with conn:
        conn.execute(
            "UPDATE categories SET name = ? WHERE id = ?",
            (new_name, category_id),
        )
    return get_by_id(conn, category_id)


def _row_to_category(row: sqlite3.Row) -> Category:
    return Category(
        id=row["id"],
        chat_id=row["chat_id"],
        name=row["name"],
        kind=row["kind"],
        is_archived=bool(row["is_archived"]),
        created_at=datetime.fromisoformat(row["created_at"]),
    )
