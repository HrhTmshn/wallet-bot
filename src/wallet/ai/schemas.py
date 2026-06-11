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

