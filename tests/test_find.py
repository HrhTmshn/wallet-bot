import asyncio
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from wallet.ai.interfaces import AIProviderError, AIRateLimited
from wallet.ai.router import FallbackSearchFilterExtractor
from wallet.ai.schemas import ChatContext, SearchFilter
from wallet.domain.models import TransactionFilter
from wallet.infra.clock import now_utc
from wallet.storage import category_repo, chat_repo, search_repo, transaction_repo
from wallet.storage.db import migrations_dir, register_functions, run_migrations
from wallet.telegram.routers import find as find_router
from wallet.telegram.routers.tx_edit import _fmt_scope, _ListScope, _parse_scope


@pytest.fixture
def conn() -> sqlite3.Connection:
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = ON")
    register_functions(c)
    run_migrations(c, migrations_dir())
    yield c
    c.close()


@pytest.fixture
def chat(conn: sqlite3.Connection):
    chat_repo.create_pending(conn, 8001, "private", "Find Tester")
    chat_repo.set_status(conn, 8001, "active")
    return chat_repo.get_by_tg_id(conn, 8001)


def _mk(conn, chat, cat, *, amount, kind="expense", note=None, occurred_at=None):
    return transaction_repo.create(
        conn, chat_id=chat.id, category_id=cat.id, amount=amount,
        kind=kind, source="manual", note=note, occurred_at=occurred_at,
    )


@pytest.fixture
def seeded(conn, chat):
    food = category_repo.create(conn, chat.id, "Еда", "expense")
    smokes = category_repo.create(conn, chat.id, "Сигареты", "expense")
    salary = category_repo.create(conn, chat.id, "Зарплата", "income")
    base = datetime(2026, 6, 10, 12, 0, tzinfo=timezone.utc)
    _mk(conn, chat, food, amount=40, note="хлеб", occurred_at=base)
    _mk(conn, chat, food, amount=200, note="Мясо куриное", occurred_at=base - timedelta(days=5))
    _mk(conn, chat, smokes, amount=90, note="Lucky Strike", occurred_at=base - timedelta(days=1))
    _mk(conn, chat, smokes, amount=95, note="стики", occurred_at=base - timedelta(days=20))
    _mk(conn, chat, salary, amount=25000, kind="income", note="зп", occurred_at=base)
    return {"food": food, "smokes": smokes, "salary": salary, "base": base}


# --- transaction_repo filters ---

def test_filter_note_like_case_insensitive(conn, chat, seeded):
    flt = TransactionFilter(note_keywords=["мясо"])
    assert transaction_repo.count_by_filters(conn, chat.id, flt) == 1
    rows = transaction_repo.list_by_filters(conn, chat.id, flt, limit=10)
    assert rows[0].note == "Мясо куриное"


def test_filter_amount_max(conn, chat, seeded):
    flt = TransactionFilter(amount_max=95)
    notes = {t.note for t in transaction_repo.list_by_filters(conn, chat.id, flt, limit=10)}
    assert notes == {"хлеб", "Lucky Strike", "стики"}


def test_filter_amount_min(conn, chat, seeded):
    flt = TransactionFilter(amount_min=200)
    assert transaction_repo.count_by_filters(conn, chat.id, flt) == 2  # meat 200, salary 25000


def test_filter_amount_exact_range(conn, chat, seeded):
    flt = TransactionFilter(amount_min=90, amount_max=90)
    rows = transaction_repo.list_by_filters(conn, chat.id, flt, limit=10)
    assert len(rows) == 1 and rows[0].note == "Lucky Strike"


def test_filter_category(conn, chat, seeded):
    flt = TransactionFilter(category_name="Сигареты")
    assert transaction_repo.count_by_filters(conn, chat.id, flt) == 2


def test_filter_kind(conn, chat, seeded):
    flt = TransactionFilter(kind="income")
    rows = transaction_repo.list_by_filters(conn, chat.id, flt, limit=10)
    assert len(rows) == 1 and rows[0].kind == "income"


def test_filter_date_range(conn, chat, seeded):
    base = seeded["base"]
    flt = TransactionFilter(
        date_start=base - timedelta(days=2), date_end=base + timedelta(seconds=1)
    )
    # bread (base), Lucky Strike (base-1d), salary (base) → 3
    assert transaction_repo.count_by_filters(conn, chat.id, flt) == 3


def test_filter_combo_category_and_amount(conn, chat, seeded):
    flt = TransactionFilter(category_name="Сигареты", amount_max=90)
    rows = transaction_repo.list_by_filters(conn, chat.id, flt, limit=10)
    assert len(rows) == 1 and rows[0].note == "Lucky Strike"


def test_filter_empty_returns_all(conn, chat, seeded):
    flt = TransactionFilter()
    assert transaction_repo.count_by_filters(conn, chat.id, flt) == 5


def test_filter_pagination(conn, chat, seeded):
    flt = TransactionFilter()
    page0 = transaction_repo.list_by_filters(conn, chat.id, flt, limit=2, offset=0)
    page1 = transaction_repo.list_by_filters(conn, chat.id, flt, limit=2, offset=2)
    assert len(page0) == 2 and len(page1) == 2
    assert {t.id for t in page0}.isdisjoint({t.id for t in page1})


def test_filter_category_not_found_yields_zero(conn, chat, seeded):
    flt = TransactionFilter(category_name="Несуществующая")
    assert transaction_repo.count_by_filters(conn, chat.id, flt) == 0


def test_filter_note_keywords_or(conn, chat, seeded):
    # two spellings/synonyms are OR-ed
    flt = TransactionFilter(note_keywords=["стики", "Lucky"])
    rows = transaction_repo.list_by_filters(conn, chat.id, flt, limit=10)
    assert {t.note for t in rows} == {"стики", "Lucky Strike"}


def test_filter_note_keywords_and_category(conn, chat, seeded):
    # note_keywords OR-ed among themselves, but AND-ed with the category
    flt = TransactionFilter(note_keywords=["стики", "хлеб"], category_name="Сигареты")
    rows = transaction_repo.list_by_filters(conn, chat.id, flt, limit=10)
    assert {t.note for t in rows} == {"стики"}  # bread in «Еда» is cut off by the category


def test_distinct_notes_returns_notes_with_category(conn, chat, seeded):
    notes = transaction_repo.distinct_notes(conn, chat.id, limit=40)
    pairs = dict(notes)
    assert pairs["Мясо куриное"] == "Еда"
    assert pairs["Lucky Strike"] == "Сигареты"
    assert len(notes) == 5  # all 5 notes are distinct


def test_distinct_notes_respects_limit(conn, chat, seeded):
    assert len(transaction_repo.distinct_notes(conn, chat.id, limit=2)) == 2


def test_nonempty_categories_exclude_empty(conn, chat, seeded):
    # an empty category (no transactions) is not passed to the search context
    category_repo.create(conn, chat.id, "ЖКХ", "expense")  # no transactions
    names = {c.name for c in category_repo.list_nonempty_for_chat(conn, chat.id)}
    assert names == {"Еда", "Сигареты", "Зарплата"}
    assert "ЖКХ" not in names
    # the intake list (all categories) still sees the empty one
    all_names = {c.name for c in category_repo.list_for_chat(conn, chat.id)}
    assert "ЖКХ" in all_names


# --- scope token round-trip ---

def test_scope_global_token():
    assert _fmt_scope(_ListScope(3, None)) == "3"
    assert _parse_scope("3") == _ListScope(3, None)


def test_scope_filtered_token():
    assert _fmt_scope(_ListScope(3, "ab12cd34ef")) == "3.ab12cd34ef"
    assert _parse_scope("3.ab12cd34ef") == _ListScope(3, "ab12cd34ef")


def test_scope_round_trip():
    for scope in (_ListScope(0, None), _ListScope(7, None), _ListScope(2, "deadbeef01")):
        assert _parse_scope(_fmt_scope(scope)) == scope


# --- search_repo ---

def test_session_round_trip(conn, chat):
    flt = TransactionFilter(
        note_keywords=["долг"], amount_min=2000, amount_max=2000,
        date_start=datetime(2026, 6, 1, tzinfo=timezone.utc),
        date_end=datetime(2026, 7, 1, tzinfo=timezone.utc),
        category_name="Друзья", kind="expense",
    )
    search_repo.create_session(conn, chat_id=chat.id, sid="abc123", flt=flt, header="🔎 тест")
    s = search_repo.get_session(conn, chat.id, "abc123")
    assert s is not None
    assert s.header == "🔎 тест"
    assert s.filter == flt


def test_session_missing_returns_none(conn, chat):
    assert search_repo.get_session(conn, chat.id, "nope") is None


def test_session_cleanup(conn, chat):
    flt = TransactionFilter(note_keywords=["x"])
    search_repo.create_session(conn, chat_id=chat.id, sid="old", flt=flt, header="h")
    old = (now_utc() - timedelta(hours=48)).isoformat(timespec="seconds")
    conn.execute("UPDATE search_sessions SET created_at = ? WHERE sid = 'old'", (old,))
    conn.commit()
    assert search_repo.cleanup_sessions(conn, hours=24) == 1
    assert search_repo.get_session(conn, chat.id, "old") is None


def test_pending_search_crud(conn, chat):
    assert search_repo.find_pending(conn, chat.id, 555) is False
    search_repo.create_pending(conn, chat_id=chat.id, prompt_msg_id=555)
    assert search_repo.find_pending(conn, chat.id, 555) is True
    assert search_repo.delete_pending(conn, chat.id, 555) is True
    assert search_repo.find_pending(conn, chat.id, 555) is False


def test_pending_search_cleanup(conn, chat):
    search_repo.create_pending(conn, chat_id=chat.id, prompt_msg_id=1)
    old = (now_utc() - timedelta(hours=48)).isoformat(timespec="seconds")
    conn.execute("UPDATE pending_searches SET created_at = ? WHERE prompt_msg_id = 1", (old,))
    conn.commit()
    assert search_repo.cleanup_pending(conn, hours=24) == 1


def test_migration_schema_version_14(conn):
    version = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
    assert version >= 14


# --- SearchFilter schema ---

def test_searchfilter_naive_date_rejected():
    with pytest.raises(Exception):
        SearchFilter.model_validate({"date_start": "2026-06-01T00:00:00"})


def test_searchfilter_converts_to_utc():
    f = SearchFilter.model_validate({"date_start": "2026-06-01T00:00:00+03:00"})
    assert f.date_start.tzinfo == timezone.utc
    assert f.date_start.hour == 21  # previous day 21:00 UTC


def test_searchfilter_all_none_valid():
    f = SearchFilter.model_validate({})
    assert f.note_keywords == [] and f.clarification_needed is None


# --- FallbackSearchFilterExtractor ---

def _ctx():
    return ChatContext(
        now_utc=datetime(2026, 6, 5, 12, 0, tzinfo=timezone.utc),
        timezone="Europe/Kyiv", currency="UAH", categories=[],
    )


class _SearchStub:
    def __init__(self, result):
        self.result = result
        self.calls = 0

    async def extract_filter(self, text, ctx):
        self.calls += 1
        return self.result


class _SearchFailing:
    def __init__(self, exc):
        self.exc = exc
        self.calls = 0

    async def extract_filter(self, text, ctx):
        self.calls += 1
        raise self.exc


def test_search_fallback_primary_ok():
    primary = _SearchStub(SearchFilter(note_keywords=["a"]))
    fallback = _SearchStub(SearchFilter(note_keywords=["b"]))
    r = FallbackSearchFilterExtractor(primary, fallback)
    out = asyncio.run(r.extract_filter("x", _ctx()))
    assert out.note_keywords == ["a"]
    assert fallback.calls == 0


def test_search_fallback_on_error():
    primary = _SearchFailing(AIRateLimited("429"))
    fallback = _SearchStub(SearchFilter(note_keywords=["b"]))
    r = FallbackSearchFilterExtractor(primary, fallback)
    out = asyncio.run(r.extract_filter("x", _ctx()))
    assert out.note_keywords == ["b"]
    assert primary.calls == 1 and fallback.calls == 1


def test_search_fallback_both_fail():
    r = FallbackSearchFilterExtractor(
        _SearchFailing(AIProviderError("a")), _SearchFailing(AIProviderError("b"))
    )
    with pytest.raises(AIProviderError):
        asyncio.run(r.extract_filter("x", _ctx()))


# --- maybe_handle_find_reply branches ---

class _FakeReplyTo:
    def __init__(self, message_id):
        self.message_id = message_id
        self.edits = []

    async def edit_text(self, text, **kw):
        self.edits.append(text)


class _FakeChat:
    def __init__(self, tg_id):
        self.id = tg_id


class _FakeMessage:
    def __init__(self, reply_to_id=None):
        self.reply_to_message = _FakeReplyTo(reply_to_id) if reply_to_id else None
        self.chat = _FakeChat(12345)
        self.bot = None
        self.replies = []
        self.answers = []

    async def reply(self, text, **kw):
        self.replies.append(text)

    async def answer(self, text, **kw):
        self.answers.append(text)

    @property
    def edits(self):
        return self.reply_to_message.edits if self.reply_to_message else []


def _handle(msg, conn, chat, extractor):
    return asyncio.run(
        find_router.maybe_handle_find_reply(msg, "запрос", conn, chat, extractor)
    )


def test_reply_no_reply_to_returns_false(conn, chat):
    msg = _FakeMessage(reply_to_id=None)
    assert _handle(msg, conn, chat, _SearchStub(SearchFilter())) is False


def test_reply_unknown_prompt_returns_false(conn, chat):
    msg = _FakeMessage(reply_to_id=777)
    assert _handle(msg, conn, chat, _SearchStub(SearchFilter(note_keywords=["x"]))) is False


def test_reply_clarification(conn, chat):
    search_repo.create_pending(conn, chat_id=chat.id, prompt_msg_id=100)
    msg = _FakeMessage(reply_to_id=100)
    extractor = _SearchStub(SearchFilter(clarification_needed="Что искать?"))
    assert _handle(msg, conn, chat, extractor) is True
    assert any("Что искать?" in e for e in msg.edits)
    assert not msg.answers


def test_reply_empty_filter(conn, chat):
    search_repo.create_pending(conn, chat_id=chat.id, prompt_msg_id=101)
    msg = _FakeMessage(reply_to_id=101)
    assert _handle(msg, conn, chat, _SearchStub(SearchFilter())) is True
    assert any("Не понял" in e for e in msg.edits)


def test_reply_zero_results(conn, chat, seeded):
    search_repo.create_pending(conn, chat_id=chat.id, prompt_msg_id=102)
    msg = _FakeMessage(reply_to_id=102)
    extractor = _SearchStub(SearchFilter(note_keywords=["несуществующее_слово"]))
    assert _handle(msg, conn, chat, extractor) is True
    assert any("Ничего не нашёл" in e for e in msg.edits)


def test_reply_single_result_shows_card(conn, chat, seeded):
    search_repo.create_pending(conn, chat_id=chat.id, prompt_msg_id=103)
    msg = _FakeMessage(reply_to_id=103)
    extractor = _SearchStub(SearchFilter(note_keywords=["мясо"]))
    assert _handle(msg, conn, chat, extractor) is True
    assert len(msg.edits) == 1
    assert "Мясо куриное" in msg.edits[0]
    # session created
    assert conn.execute("SELECT COUNT(*) FROM search_sessions").fetchone()[0] == 1


def test_reply_multi_result_shows_list(conn, chat, seeded):
    search_repo.create_pending(conn, chat_id=chat.id, prompt_msg_id=104)
    msg = _FakeMessage(reply_to_id=104)
    extractor = _SearchStub(SearchFilter(category_name="Сигареты"))
    assert _handle(msg, conn, chat, extractor) is True
    assert len(msg.edits) == 1
    assert "Сигареты" in msg.edits[0]


def test_reply_consumes_pending(conn, chat, seeded):
    search_repo.create_pending(conn, chat_id=chat.id, prompt_msg_id=105)
    msg = _FakeMessage(reply_to_id=105)
    _handle(msg, conn, chat, _SearchStub(SearchFilter(category_name="Сигареты")))
    assert search_repo.find_pending(conn, chat.id, 105) is False


def test_reply_infra_error_keeps_pending(conn, chat, seeded):
    search_repo.create_pending(conn, chat_id=chat.id, prompt_msg_id=106)
    msg = _FakeMessage(reply_to_id=106)
    extractor = _SearchFailing(AIRateLimited("429"))
    assert _handle(msg, conn, chat, extractor) is True
    # prompt not mutated, pending alive for a retry
    assert not msg.edits
    assert msg.replies
    assert search_repo.find_pending(conn, chat.id, 106) is True
