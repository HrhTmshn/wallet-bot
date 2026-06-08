import sqlite3
from datetime import datetime, timezone

import pytest

from wallet.ai.prompts import build_user_prompt
from wallet.ai.schemas import CategoryHint, ChatContext
from wallet.storage import category_repo, chat_repo, transaction_repo
from wallet.storage.db import migrations_dir, run_migrations


@pytest.fixture
def conn() -> sqlite3.Connection:
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = ON")
    run_migrations(c, migrations_dir())
    yield c
    c.close()


@pytest.fixture
def chat_with_cats(conn: sqlite3.Connection):
    chat_repo.create_pending(conn, 5005, "private", "Mappings Tester")
    chat_repo.set_status(conn, 5005, "active")
    chat = chat_repo.get_by_tg_id(conn, 5005)
    food = category_repo.create(conn, chat.id, "Еда", "expense")
    smokes = category_repo.create(conn, chat.id, "Сигареты", "expense")
    misc = category_repo.create(conn, chat.id, "Прочее", "expense")
    return chat, {"food": food, "smokes": smokes, "misc": misc}


def _add(conn, chat_id, cat_id, note):
    transaction_repo.create(
        conn, chat_id=chat_id, category_id=cat_id, amount=100.0,
        kind="expense", source="text", note=note,
    )


def test_mappings_empty_when_no_transactions(conn: sqlite3.Connection, chat_with_cats):
    chat, _ = chat_with_cats
    assert transaction_repo.top_note_category_mappings(conn, chat.id) == []


def test_mappings_returns_pairs(conn: sqlite3.Connection, chat_with_cats):
    chat, cats = chat_with_cats
    _add(conn, chat.id, cats["food"].id, "молоко")
    _add(conn, chat.id, cats["food"].id, "хлеб")
    _add(conn, chat.id, cats["smokes"].id, "стики")

    mappings = transaction_repo.top_note_category_mappings(conn, chat.id)
    by_note = dict(mappings)
    assert by_note == {"молоко": "Еда", "хлеб": "Еда", "стики": "Сигареты"}


def test_mappings_case_insensitive_grouping(conn: sqlite3.Connection, chat_with_cats):
    chat, cats = chat_with_cats
    _add(conn, chat.id, cats["smokes"].id, "Стики")
    _add(conn, chat.id, cats["smokes"].id, "стики")
    _add(conn, chat.id, cats["smokes"].id, "СТИКИ")

    mappings = transaction_repo.top_note_category_mappings(conn, chat.id)
    note_keys = [m[0] for m in mappings]
    assert note_keys.count("стики") == 1
    assert dict(mappings)["стики"] == "Сигареты"


def test_mappings_dominant_category_wins(conn: sqlite3.Connection, chat_with_cats):
    chat, cats = chat_with_cats
    _add(conn, chat.id, cats["misc"].id, "стики")
    _add(conn, chat.id, cats["smokes"].id, "стики")
    _add(conn, chat.id, cats["smokes"].id, "стики")
    _add(conn, chat.id, cats["smokes"].id, "стики")

    mappings = dict(transaction_repo.top_note_category_mappings(conn, chat.id))
    assert mappings["стики"] == "Сигареты"


def test_mappings_skips_null_and_empty_notes(conn: sqlite3.Connection, chat_with_cats):
    chat, cats = chat_with_cats
    _add(conn, chat.id, cats["food"].id, None)
    _add(conn, chat.id, cats["food"].id, "")
    _add(conn, chat.id, cats["food"].id, "   ")
    _add(conn, chat.id, cats["food"].id, "хлеб")

    mappings = transaction_repo.top_note_category_mappings(conn, chat.id)
    assert mappings == [("хлеб", "Еда")]


def test_mappings_respects_limit(conn: sqlite3.Connection, chat_with_cats):
    chat, cats = chat_with_cats
    for i in range(50):
        _add(conn, chat.id, cats["food"].id, f"item-{i}")

    assert len(transaction_repo.top_note_category_mappings(conn, chat.id, limit=10)) == 10
    assert len(transaction_repo.top_note_category_mappings(conn, chat.id, limit=30)) == 30


def test_mappings_isolated_per_chat(conn: sqlite3.Connection, chat_with_cats):
    chat, cats = chat_with_cats
    _add(conn, chat.id, cats["smokes"].id, "стики")

    chat_repo.create_pending(conn, 6006, "private", "Other")
    chat_repo.set_status(conn, 6006, "active")
    other = chat_repo.get_by_tg_id(conn, 6006)
    other_food = category_repo.create(conn, other.id, "Еда", "expense")
    _add(conn, other.id, other_food.id, "хлеб")

    assert transaction_repo.top_note_category_mappings(conn, chat.id) == [("стики", "Сигареты")]
    assert transaction_repo.top_note_category_mappings(conn, other.id) == [("хлеб", "Еда")]


def test_create_stores_note(conn: sqlite3.Connection, chat_with_cats):
    chat, cats = chat_with_cats
    tx = transaction_repo.create(
        conn, chat_id=chat.id, category_id=cats["food"].id,
        amount=42.0, kind="expense", source="text", note="хлеб",
    )
    assert tx.note == "хлеб"
    refetched = transaction_repo.get_by_id(conn, tx.id)
    assert refetched.note == "хлеб"


def test_prompt_includes_mappings_section_when_non_empty():
    ctx = ChatContext(
        now_utc=datetime.now(timezone.utc),
        timezone="Europe/Kyiv",
        currency="UAH",
        categories=[CategoryHint(name="Еда", kind="expense")],
        learned_mappings=[("стики", "Сигареты"), ("хитсы", "Сигареты")],
    )
    prompt = build_user_prompt("купил стики 120", ctx)
    assert "История соответствий" in prompt
    assert '"стики"' in prompt
    assert "Сигареты" in prompt
    assert '"хитсы"' in prompt


def test_prompt_omits_mappings_section_when_empty():
    ctx = ChatContext(
        now_utc=datetime.now(timezone.utc),
        timezone="Europe/Kyiv",
        currency="UAH",
        categories=[CategoryHint(name="Еда", kind="expense")],
        learned_mappings=[],
    )
    prompt = build_user_prompt("купил молоко 76", ctx)
    assert "История соответствий" not in prompt


def test_prompt_works_without_learned_mappings_field():
    ctx = ChatContext(
        now_utc=datetime.now(timezone.utc),
        timezone="Europe/Kyiv",
        currency="UAH",
        categories=[CategoryHint(name="Еда", kind="expense")],
    )
    prompt = build_user_prompt("купил молоко 76", ctx)
    assert "Сообщение: купил молоко 76" in prompt
    assert "История соответствий" not in prompt
