import sqlite3
from datetime import datetime

from wallet.domain.models import (
    Transaction,
    TransactionFilter,
    TransactionKind,
    TransactionSource,
)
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
    is_lump_sum: bool = False,
    note: str | None = None,
) -> Transaction:
    when = (occurred_at or now_utc()).isoformat(timespec="seconds")
    created = now_utc().isoformat(timespec="seconds")
    with conn:
        cur = conn.execute(
            """INSERT INTO transactions
               (chat_id, category_id, amount, kind, occurred_at, source,
                raw_input, ai_confidence, added_by_tg_user_id, created_at,
                is_lump_sum, note)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                chat_id, category_id, amount, kind, when, source,
                raw_input, ai_confidence, added_by_tg_user_id, created,
                1 if is_lump_sum else 0, note,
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


def list_recent(
    conn: sqlite3.Connection,
    chat_id: int,
    *,
    limit: int,
    offset: int = 0,
) -> list[Transaction]:
    rows = conn.execute(
        """SELECT * FROM transactions
           WHERE chat_id = ?
           ORDER BY occurred_at DESC, id DESC
           LIMIT ? OFFSET ?""",
        (chat_id, limit, offset),
    ).fetchall()
    return [_row_to_transaction(r) for r in rows]


def count_for_chat(conn: sqlite3.Connection, chat_id: int) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM transactions WHERE chat_id = ?", (chat_id,)
    ).fetchone()
    return int(row["n"])


def _filters_where(chat_id: int, flt: TransactionFilter) -> tuple[str, list]:
    sql = " WHERE chat_id = ?"
    params: list = [chat_id]
    if flt.note_keywords:
        clauses = []
        for kw in flt.note_keywords:
            clauses.append("pylower(note) LIKE pylower(?)")
            params.append(f"%{kw}%")
        sql += " AND note IS NOT NULL AND (" + " OR ".join(clauses) + ")"
    if flt.amount_min is not None:
        sql += " AND amount >= ?"
        params.append(flt.amount_min)
    if flt.amount_max is not None:
        sql += " AND amount <= ?"
        params.append(flt.amount_max)
    if flt.date_start is not None:
        sql += " AND occurred_at >= ?"
        params.append(flt.date_start.isoformat(timespec="seconds"))
    if flt.date_end is not None:
        sql += " AND occurred_at < ?"
        params.append(flt.date_end.isoformat(timespec="seconds"))
    if flt.category_name:
        sql += " AND category_id IN (SELECT id FROM categories WHERE chat_id = ? AND name = ?)"
        params.extend([chat_id, flt.category_name])
    if flt.kind:
        sql += " AND kind = ?"
        params.append(flt.kind)
    return sql, params


def list_by_filters(
    conn: sqlite3.Connection,
    chat_id: int,
    flt: TransactionFilter,
    *,
    limit: int,
    offset: int = 0,
) -> list[Transaction]:
    where, params = _filters_where(chat_id, flt)
    sql = (
        "SELECT * FROM transactions" + where
        + " ORDER BY occurred_at DESC, id DESC LIMIT ? OFFSET ?"
    )
    rows = conn.execute(sql, [*params, limit, offset]).fetchall()
    return [_row_to_transaction(r) for r in rows]


def count_by_filters(
    conn: sqlite3.Connection, chat_id: int, flt: TransactionFilter
) -> int:
    where, params = _filters_where(chat_id, flt)
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM transactions" + where, params
    ).fetchone()
    return int(row["n"])


def update_amount(
    conn: sqlite3.Connection, tx_id: int, chat_id: int, amount: float
) -> bool:
    with conn:
        cur = conn.execute(
            "UPDATE transactions SET amount = ? WHERE id = ? AND chat_id = ?",
            (amount, tx_id, chat_id),
        )
    return cur.rowcount > 0


def update_note(
    conn: sqlite3.Connection, tx_id: int, chat_id: int, note: str | None
) -> bool:
    with conn:
        cur = conn.execute(
            "UPDATE transactions SET note = ? WHERE id = ? AND chat_id = ?",
            (note, tx_id, chat_id),
        )
    return cur.rowcount > 0


def update_occurred_at(
    conn: sqlite3.Connection, tx_id: int, chat_id: int, occurred_at_utc: datetime
) -> bool:
    with conn:
        cur = conn.execute(
            "UPDATE transactions SET occurred_at = ? WHERE id = ? AND chat_id = ?",
            (occurred_at_utc.isoformat(timespec="seconds"), tx_id, chat_id),
        )
    return cur.rowcount > 0


def update_category(
    conn: sqlite3.Connection, tx_id: int, chat_id: int, category_id: int
) -> bool:
    with conn:
        cur = conn.execute(
            "UPDATE transactions SET category_id = ? WHERE id = ? AND chat_id = ?",
            (category_id, tx_id, chat_id),
        )
    return cur.rowcount > 0


def update_kind(
    conn: sqlite3.Connection,
    tx_id: int,
    chat_id: int,
    kind: TransactionKind,
    *,
    reset_lump: bool = False,
) -> bool:
    with conn:
        if reset_lump:
            cur = conn.execute(
                "UPDATE transactions SET kind = ?, is_lump_sum = 0 "
                "WHERE id = ? AND chat_id = ?",
                (kind, tx_id, chat_id),
            )
        else:
            cur = conn.execute(
                "UPDATE transactions SET kind = ? WHERE id = ? AND chat_id = ?",
                (kind, tx_id, chat_id),
            )
    return cur.rowcount > 0


def update_is_lump_sum(
    conn: sqlite3.Connection, tx_id: int, chat_id: int, is_lump_sum: bool
) -> bool:
    with conn:
        cur = conn.execute(
            "UPDATE transactions SET is_lump_sum = ? WHERE id = ? AND chat_id = ?",
            (1 if is_lump_sum else 0, tx_id, chat_id),
        )
    return cur.rowcount > 0


def delete(conn: sqlite3.Connection, tx_id: int, chat_id: int) -> bool:
    with conn:
        cur = conn.execute(
            "DELETE FROM transactions WHERE id = ? AND chat_id = ?",
            (tx_id, chat_id),
        )
    return cur.rowcount > 0


def sum_by_kind(
    conn: sqlite3.Connection,
    chat_id: int,
    start_utc: datetime,
    end_utc: datetime,
) -> dict[str, float]:
    rows = conn.execute(
        """SELECT kind, COALESCE(SUM(amount), 0) AS total
           FROM transactions
           WHERE chat_id = ? AND occurred_at >= ? AND occurred_at < ?
           GROUP BY kind""",
        (
            chat_id,
            start_utc.isoformat(timespec="seconds"),
            end_utc.isoformat(timespec="seconds"),
        ),
    ).fetchall()
    return {row["kind"]: float(row["total"]) for row in rows}


def sum_by_kind_all(conn: sqlite3.Connection, chat_id: int) -> dict[str, float]:
    rows = conn.execute(
        """SELECT kind, COALESCE(SUM(amount), 0) AS total
           FROM transactions
           WHERE chat_id = ?
           GROUP BY kind""",
        (chat_id,),
    ).fetchall()
    return {row["kind"]: float(row["total"]) for row in rows}


def aggregate_by_category(
    conn: sqlite3.Connection,
    chat_id: int,
    start_utc: datetime,
    end_utc: datetime,
    *,
    kind: TransactionKind | None = None,
) -> list[tuple[str, TransactionKind, float]]:
    sql = (
        "SELECT c.name AS name, t.kind AS kind, COALESCE(SUM(t.amount), 0) AS total "
        "FROM transactions t "
        "JOIN categories c ON c.id = t.category_id "
        "WHERE t.chat_id = ? AND t.occurred_at >= ? AND t.occurred_at < ?"
    )
    params: list = [
        chat_id,
        start_utc.isoformat(timespec="seconds"),
        end_utc.isoformat(timespec="seconds"),
    ]
    if kind is not None:
        sql += " AND t.kind = ?"
        params.append(kind)
    sql += " GROUP BY c.name, t.kind ORDER BY total DESC"
    rows = conn.execute(sql, params).fetchall()
    return [(r["name"], r["kind"], float(r["total"])) for r in rows]


def wallet_balance_asof(
    conn: sqlite3.Connection, chat_id: int, at_utc: datetime
) -> float:
    """Вечный баланс кошелька на момент времени (все операции с occurred_at <= at_utc)."""
    row = conn.execute(
        """SELECT COALESCE(SUM(
                CASE kind
                    WHEN 'income' THEN amount
                    WHEN 'withdrawal' THEN amount
                    WHEN 'saving' THEN -amount
                    WHEN 'expense' THEN -amount
                    ELSE 0
                END), 0) AS bal
           FROM transactions
           WHERE chat_id = ? AND occurred_at <= ?""",
        (chat_id, at_utc.isoformat(timespec="seconds")),
    ).fetchone()
    return float(row["bal"])


def aggregate_expense_split(
    conn: sqlite3.Connection,
    chat_id: int,
    start_utc: datetime,
    end_utc: datetime,
) -> list[tuple[str, float, float]]:
    """Расходы по категориям, расщеплённые на ежедневные/разовые.

    Возвращает [(category_name, daily_sum, lump_sum), ...] по убыванию суммы.
    """
    rows = conn.execute(
        """SELECT c.name AS name,
                  COALESCE(SUM(CASE WHEN t.is_lump_sum = 0 THEN t.amount ELSE 0 END), 0) AS daily,
                  COALESCE(SUM(CASE WHEN t.is_lump_sum = 1 THEN t.amount ELSE 0 END), 0) AS lump
           FROM transactions t
           JOIN categories c ON c.id = t.category_id
           WHERE t.chat_id = ? AND t.kind = 'expense'
             AND t.occurred_at >= ? AND t.occurred_at < ?
           GROUP BY c.name
           ORDER BY (daily + lump) DESC""",
        (
            chat_id,
            start_utc.isoformat(timespec="seconds"),
            end_utc.isoformat(timespec="seconds"),
        ),
    ).fetchall()
    return [(r["name"], float(r["daily"]), float(r["lump"])) for r in rows]


def aggregate_notes_for_advice(
    conn: sqlite3.Connection,
    chat_id: int,
    start_utc: datetime,
    end_utc: datetime,
) -> list[tuple[str, str, bool, int, float]]:
    """Сгруппированные заметки расходов для AI-совета.

    [(category, note, is_lump, count, total), ...]: заметки нормализованы по
    LOWER(note), но возвращается «представительный» оригинал. Сортировка по
    категории, внутри — по сумме убыв. Передаётся целиком (AI видит весь хвост,
    включая раздробленный мусор), без обрезки до топ-N.
    """
    rows = conn.execute(
        """SELECT c.name AS category,
                  COALESCE(NULLIF(TRIM(t.note), ''), '(без заметки)') AS note,
                  t.is_lump_sum AS is_lump,
                  COUNT(*) AS cnt,
                  COALESCE(SUM(t.amount), 0) AS total
           FROM transactions t
           JOIN categories c ON c.id = t.category_id
           WHERE t.chat_id = ? AND t.kind = 'expense'
             AND t.occurred_at >= ? AND t.occurred_at < ?
           GROUP BY c.name, LOWER(COALESCE(NULLIF(TRIM(t.note), ''), '(без заметки)')), t.is_lump_sum
           ORDER BY c.name, total DESC""",
        (
            chat_id,
            start_utc.isoformat(timespec="seconds"),
            end_utc.isoformat(timespec="seconds"),
        ),
    ).fetchall()
    return [
        (r["category"], r["note"], bool(r["is_lump"]), int(r["cnt"]), float(r["total"]))
        for r in rows
    ]


def sum_lump_in_period(
    conn: sqlite3.Connection,
    chat_id: int,
    start_utc: datetime,
    end_utc: datetime,
) -> float:
    row = conn.execute(
        """SELECT COALESCE(SUM(amount), 0) AS total
           FROM transactions
           WHERE chat_id = ? AND occurred_at >= ? AND occurred_at < ?
             AND kind = 'expense' AND is_lump_sum = 1""",
        (
            chat_id,
            start_utc.isoformat(timespec="seconds"),
            end_utc.isoformat(timespec="seconds"),
        ),
    ).fetchone()
    return float(row["total"])


def top_note_category_mappings(
    conn: sqlite3.Connection, chat_id: int, *, limit: int = 30
) -> list[tuple[str, str]]:
    rows = conn.execute(
        """SELECT LOWER(t.note) AS note_key, c.name AS category, COUNT(*) AS cnt
           FROM transactions t
           JOIN categories c ON c.id = t.category_id
           WHERE t.chat_id = ?
             AND t.note IS NOT NULL
             AND TRIM(t.note) != ''
           GROUP BY LOWER(t.note), c.name
           ORDER BY cnt DESC""",
        (chat_id,),
    ).fetchall()

    best: dict[str, tuple[str, int]] = {}
    for r in rows:
        note_key = r["note_key"]
        if note_key not in best:
            best[note_key] = (r["category"], r["cnt"])

    sorted_mappings = sorted(best.items(), key=lambda x: x[1][1], reverse=True)
    return [(note, cat) for note, (cat, _) in sorted_mappings[:limit]]


def distinct_notes(
    conn: sqlite3.Connection, chat_id: int, *, limit: int = 40
) -> list[tuple[str, str]]:
    """Самые частые уникальные заметки (оригинальное написание) + их категория.

    Для «заземления» поискового AI: видя реальные заметки, он подбирает точные
    написания (включая опечатки, как они записаны) и не путает заметку с категорией.
    """
    rows = conn.execute(
        """SELECT t.note AS note, c.name AS category, COUNT(*) AS cnt
           FROM transactions t
           JOIN categories c ON c.id = t.category_id
           WHERE t.chat_id = ? AND t.note IS NOT NULL AND TRIM(t.note) != ''
           GROUP BY t.note, c.name
           ORDER BY cnt DESC, t.note
           LIMIT ?""",
        (chat_id, limit),
    ).fetchall()
    return [(r["note"], r["category"]) for r in rows]


def sum_today_non_lump(
    conn: sqlite3.Connection,
    chat_id: int,
    start_utc: datetime,
    end_utc: datetime,
) -> float:
    row = conn.execute(
        """SELECT COALESCE(SUM(amount), 0) AS total
           FROM transactions
           WHERE chat_id = ? AND occurred_at >= ? AND occurred_at < ?
             AND kind = 'expense' AND is_lump_sum = 0""",
        (
            chat_id,
            start_utc.isoformat(timespec="seconds"),
            end_utc.isoformat(timespec="seconds"),
        ),
    ).fetchone()
    return float(row["total"])


def _row_to_transaction(row: sqlite3.Row) -> Transaction:
    keys = row.keys()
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
        is_lump_sum=bool(row["is_lump_sum"]) if "is_lump_sum" in keys else False,
        note=row["note"] if "note" in keys else None,
    )
