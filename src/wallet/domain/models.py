from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

ChatKind = Literal["private", "group", "supergroup", "channel"]
ChatStatus = Literal["pending", "active", "blocked"]
TransactionKind = Literal["income", "expense", "saving", "withdrawal"]
TransactionSource = Literal["text", "voice", "receipt", "manual"]


@dataclass(frozen=True)
class Chat:
    id: int
    telegram_chat_id: int
    kind: ChatKind
    title: str | None
    status: ChatStatus
    currency: str
    timezone: str
    created_at: datetime
    approved_at: datetime | None
    pay_day: int | None = None
    max_daily_plan: float | None = None
    hide_amounts: bool = False
    silent: bool = False
    hide_savings: bool = False
    chart_theme: str = "light"


@dataclass(frozen=True)
class TelegramUser:
    telegram_user_id: int
    username: str | None
    first_name: str | None
    last_name: str | None
    first_seen_at: datetime

    def display(self) -> str:
        if self.username:
            return f"@{self.username}"
        name = " ".join(p for p in (self.first_name, self.last_name) if p)
        return name or f"id:{self.telegram_user_id}"


@dataclass(frozen=True)
class Category:
    id: int
    chat_id: int
    name: str
    kind: TransactionKind
    is_archived: bool
    created_at: datetime


@dataclass(frozen=True)
class Transaction:
    id: int
    chat_id: int
    category_id: int
    amount: float
    kind: TransactionKind
    occurred_at: datetime
    source: TransactionSource
    raw_input: str | None
    ai_confidence: float | None
    added_by_tg_user_id: int | None
    created_at: datetime
    is_lump_sum: bool = False
    note: str | None = None


@dataclass(frozen=True)
class PendingExtraction:
    id: int
    chat_id: int
    preview_msg_id: int | None
    raw_text: str
    transactions_json: str
    source: TransactionSource
    confidence: float
    created_at: datetime
    awaiting_new_cat_for_idx: int | None = None


TxEditField = Literal["amount", "note", "date", "new_category"]


@dataclass(frozen=True)
class PendingTxEdit:
    chat_id: int
    prompt_msg_id: int
    transaction_id: int
    field: TxEditField
    card_msg_id: int
    list_page: int
    created_at: datetime
    list_sid: str | None = None


@dataclass(frozen=True)
class TransactionFilter:
    """Набор фильтров для поиска транзакций (выход AI + хранится в search_sessions).

    note_keywords объединяются между собой по ИЛИ (варианты написания/синонимы),
    но с остальными полями (категория/сумма/дата/вид) — по И.
    """
    note_keywords: list[str] = field(default_factory=list)
    amount_min: float | None = None
    amount_max: float | None = None
    date_start: datetime | None = None
    date_end: datetime | None = None
    category_name: str | None = None
    kind: TransactionKind | None = None

    def is_empty(self) -> bool:
        return not self.note_keywords and all(
            v is None
            for v in (
                self.amount_min, self.amount_max,
                self.date_start, self.date_end, self.category_name, self.kind,
            )
        )


@dataclass(frozen=True)
class SearchSession:
    chat_id: int
    sid: str
    filter: TransactionFilter
    header: str
    created_at: datetime
