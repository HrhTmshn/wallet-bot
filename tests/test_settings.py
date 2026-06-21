import sqlite3
from datetime import datetime, timezone

from wallet.domain.models import Chat
from wallet.storage import report_repo
from wallet.storage.db import migrations_dir, run_migrations
from wallet.telegram.routers.settings import (
    _maxplan_word,
    _onoff,
    _panel_markup,
    _parse_hhmm,
    _payday_word,
    _render_panel,
    _schedule_map,
)


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    run_migrations(c, migrations_dir())
    return c


def _chat(**over) -> Chat:
    base = dict(
        id=1, telegram_chat_id=111, kind="private", title=None, status="active",
        currency="UAH", timezone="UTC",
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc), approved_at=None,
        pay_day=None,
    )
    base.update(over)
    return Chat(**base)


def _button_texts(markup) -> list[str]:
    return [b.text for row in markup.inline_keyboard for b in row]


def _callbacks(markup) -> list[str]:
    return [b.callback_data for row in markup.inline_keyboard for b in row]


def test_onoff():
    assert _onoff(True) == "вкл"
    assert _onoff(False) == "выкл"


def test_parse_hhmm():
    assert _parse_hhmm("21:00") == (21, 0)
    assert _parse_hhmm("9:5") == (9, 5)
    assert _parse_hhmm("25:00") is None
    assert _parse_hhmm("21:60") is None
    assert _parse_hhmm("off") is None


def test_payday_word():
    assert _payday_word(_chat(pay_day=None)) == "календарный месяц"
    assert _payday_word(_chat(pay_day=10)) == "10 число"


def test_maxplan_word():
    assert _maxplan_word(_chat(max_daily_plan=None)) == "не задан"
    assert "500.00" in _maxplan_word(_chat(max_daily_plan=500.0))
    hidden = _maxplan_word(_chat(max_daily_plan=500.0, hide_amounts=True))
    assert "tg-spoiler" in hidden


def test_panel_all_off_default():
    chat = _chat()
    text, markup = _render_panel(chat, {})
    assert "🔕 Тихий режим — выкл" in text
    assert "💰 День зарплаты — календарный месяц" in text
    assert "🎯 Потолок плана — не задан" in text
    assert "🙈 Скрывать суммы — выкл" in text
    assert "🐷 Скрывать копилку — выкл" in text
    assert "🎨 Тема графиков — светлая" in text
    # все авто-отчёты выключены
    assert "• День — выкл" in text
    assert "• Месяц — выкл" in text
    # каждый период предлагает «включить»
    texts = _button_texts(markup)
    assert "📊 День — включить" in texts
    assert "📊 Месяц — включить" in texts
    cbs = _callbacks(markup)
    assert {"set:tog:silent", "set:tog:hide", "set:tog:savings", "set:tog:theme"} <= set(cbs)
    assert "set:ar:month" in cbs
    assert "set:close" in cbs


def test_panel_reflects_enabled_toggles():
    chat = _chat(silent=True, hide_amounts=True, hide_savings=True, chart_theme="dark")
    text, markup = _render_panel(chat, {})
    assert "🔕 Тихий режим — вкл" in text
    assert "🎨 Тема графиков — тёмная" in text
    texts = _button_texts(markup)
    assert "🔕 Тихий: вкл" in texts
    assert "🎨 Тема: тёмная" in texts


def test_panel_enabled_autoreport_shows_time_and_change():
    chat = _chat()
    schedule = {"month": (21, 0), "day": (9, 5)}
    text, markup = _render_panel(chat, schedule)
    assert "• Месяц — 21:00" in text
    assert "• День — 09:05" in text
    assert "• Неделя — выкл" in text
    texts = _button_texts(markup)
    assert "📊 Месяц 21:00 — изменить" in texts
    assert "📊 День 09:05 — изменить" in texts
    assert "📊 Неделя — включить" in texts


def test_schedule_map_from_db():
    c = _conn()
    report_repo.set_schedule(c, 1, "month", 21, 0)
    report_repo.set_schedule(c, 1, "day", 22, 30)
    assert _schedule_map(c, 1) == {"month": (21, 0), "day": (22, 30)}
    assert _schedule_map(c, 999) == {}


def test_panel_markup_has_one_row_per_period_plus_toggles():
    chat = _chat()
    markup = _panel_markup(chat, {})
    # 2 ряда тогглов (по 2) + payday/maxplan ряд + 3 периода + cat/cmd ряд + Закрыть = 8 рядов
    assert len(markup.inline_keyboard) == 8
    cbs = [b.callback_data for row in markup.inline_keyboard for b in row]
    assert {"set:tog:silent", "set:tog:hide", "set:tog:savings", "set:tog:theme",
            "set:payday", "set:maxplan", "cat:list", "cmd:list", "set:close"} <= set(cbs)
