from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field, field_validator

TransactionKind = Literal["income", "expense", "saving", "withdrawal"]


class CategoryHint(BaseModel):
    name: str
    kind: TransactionKind


class ChatContext(BaseModel):
    now_utc: datetime
    timezone: str
    currency: str
    categories: list[CategoryHint]
    learned_mappings: list[tuple[str, str]] = []
    notes: list[tuple[str, str]] = []  # (note, category) — для заземления поиска


class ParsedTransaction(BaseModel):
    kind: TransactionKind
    amount: float
    category_name: str
    is_new_category: bool = False
    is_lump_sum: bool = False
    occurred_at: datetime | None = None
    note: str | None = None

    @field_validator("occurred_at")
    @classmethod
    def _to_utc(cls, v: datetime | None) -> datetime | None:
        if v is None:
            return None
        if v.tzinfo is None:
            raise ValueError("occurred_at must be timezone-aware")
        return v.astimezone(timezone.utc)


class ExtractedIntent(BaseModel):
    transactions: list[ParsedTransaction] = Field(default_factory=list)
    clarification_needed: str | None = None
    confidence: float


class SearchFilter(BaseModel):
    note_keywords: list[str] = Field(default_factory=list)
    amount_min: float | None = None
    amount_max: float | None = None
    date_start: datetime | None = None
    date_end: datetime | None = None
    category_name: str | None = None
    kind: TransactionKind | None = None
    clarification_needed: str | None = None

    @field_validator("date_start", "date_end")
    @classmethod
    def _to_utc(cls, v: datetime | None) -> datetime | None:
        if v is None:
            return None
        if v.tzinfo is None:
            raise ValueError("date must be timezone-aware")
        return v.astimezone(timezone.utc)

