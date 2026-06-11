import sqlite3

from wallet.domain.models import TransactionKind
from wallet.storage import category_repo

DEFAULT_CATEGORIES: list[tuple[str, TransactionKind]] = [
    ("Зарплата", "income"),
    ("Подработка", "income"),
    ("Подарки", "income"),
    ("Еда", "expense"),
    ("Транспорт", "expense"),
    ("Аренда", "expense"),
    ("ЖКХ", "expense"),
    ("Здоровье", "expense"),
    ("Одежда", "expense"),
    ("Развлечения", "expense"),
    ("Связь", "expense"),
    ("Семейный котёл", "expense"),
    ("Прочее", "expense"),
    ("Накопления", "saving"),
    ("Возврат из накоплений", "withdrawal"),
]

WITHDRAWAL_CATEGORY_NAME = "Возврат из накоплений"


def ensure_withdrawal_category(conn: sqlite3.Connection, chat_id: int):
    existing = category_repo.get_by_name(conn, chat_id, WITHDRAWAL_CATEGORY_NAME)
    if existing is not None:
        return existing
    return category_repo.create(conn, chat_id, WITHDRAWAL_CATEGORY_NAME, "withdrawal")


def seed_categories_for_chat(conn: sqlite3.Connection, chat_id: int) -> int:
    inserted = 0
    for name, kind in DEFAULT_CATEGORIES:
        if category_repo.get_by_name(conn, chat_id, name) is None:
            category_repo.create(conn, chat_id, name, kind)
            inserted += 1
    return inserted
