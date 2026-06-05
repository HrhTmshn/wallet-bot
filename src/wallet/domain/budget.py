from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from math import ceil

from wallet.infra.clock import cycle_bounds_utc, now_utc
from wallet.storage import transaction_repo


@dataclass(frozen=True)
class MonthBudget:
    period_start_utc: datetime
    period_end_utc: datetime
    income_total: float
    saving_total: float
    expense_total: float

    @property
    def available(self) -> float:
        return self.income_total - self.saving_total

    @property
    def remaining(self) -> float:
        return self.available - self.expense_total

    def days_in_period(self) -> int:
        return max(1, (self.period_end_utc - self.period_start_utc).days)

    def target_day(self) -> float:
        return self.available / self.days_in_period()

    def days_remaining(self, ref: datetime | None = None) -> int:
        ref = ref or now_utc()
        if ref >= self.period_end_utc:
            return 0
        seconds = (self.period_end_utc - ref).total_seconds()
        return max(1, ceil(seconds / 86400))

    def remaining_per_day(self, ref: datetime | None = None) -> float:
        days_left = self.days_remaining(ref)
        if days_left == 0:
            return 0.0
        return max(0.0, self.remaining) / days_left


def build_cycle_budget(
    conn: sqlite3.Connection,
    chat_id: int,
    tz_name: str,
    pay_day: int | None,
) -> MonthBudget:
    start_utc, end_utc = cycle_bounds_utc(tz_name, pay_day)
    totals = transaction_repo.sum_by_kind(conn, chat_id, start_utc, end_utc)
    return MonthBudget(
        period_start_utc=start_utc,
        period_end_utc=end_utc,
        income_total=totals.get("income", 0.0),
        saving_total=totals.get("saving", 0.0),
        expense_total=totals.get("expense", 0.0),
    )
