from dataclasses import dataclass
from datetime import datetime
from typing import Literal

ChatKind = Literal["private", "group", "supergroup", "channel"]
ChatStatus = Literal["pending", "active", "blocked"]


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
