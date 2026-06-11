from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime
from math import ceil

from wallet.infra.clock import cycle_bounds_utc, now_utc, today_bounds_utc
from wallet.storage import transaction_repo


@dataclass(frozen=True)
class MonthBudget:
    period_start_utc: datetime
    period_end_utc: datetime
    income_total: float
    saving_total: float
    expense_total: float
    lump_total: float = 0.0
    withdrawal_total: float = 0.0
    wallet_balance: float = 0.0
    savings_balance: float = 0.0
    max_daily_plan: float | None = None

    @property
    def available(self) -> float:
        return self.income_total - self.saving_total

    @property
    def available_for_daily(self) -> float:
        return self.available - self.lump_total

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
        plan = max(0.0, self.wallet_balance) / days_left
        if self.max_daily_plan is not None:
            plan = min(plan, self.max_daily_plan)
        return plan


def build_cycle_budget(
    conn: sqlite3.Connection,
    chat_id: int,
    tz_name: str,
    pay_day: int | None,
    *,
    max_daily_plan: float | None = None,
) -> MonthBudget:
    start_utc, end_utc = cycle_bounds_utc(tz_name, pay_day)
    totals = transaction_repo.sum_by_kind(conn, chat_id, start_utc, end_utc)
    lump_total = transaction_repo.sum_lump_in_period(conn, chat_id, start_utc, end_utc)
    wallet = transaction_repo.sum_by_kind_all(conn, chat_id)
    wallet_balance = (
        wallet.get("income", 0.0)
        - wallet.get("saving", 0.0)
        - wallet.get("expense", 0.0)
        + wallet.get("withdrawal", 0.0)
    )
    savings_balance = wallet.get("saving", 0.0) - wallet.get("withdrawal", 0.0)
    return MonthBudget(
        period_start_utc=start_utc,
        period_end_utc=end_utc,
        income_total=totals.get("income", 0.0),
        saving_total=totals.get("saving", 0.0),
        expense_total=totals.get("expense", 0.0),
        lump_total=lump_total,
        withdrawal_total=totals.get("withdrawal", 0.0),
        wallet_balance=wallet_balance,
        savings_balance=savings_balance,
        max_daily_plan=max_daily_plan,
    )


@dataclass(frozen=True)
class SpendCheck:
    today_spent: float
    today_after: float
    target_day: float
    over: bool
    by: float


@dataclass(frozen=True)
class TodayPosition:
    today_spent: float
    target_day: float
    remaining: float
    over: bool


def today_position(
    conn: sqlite3.Connection,
    chat_id: int,
    tz_name: str,
    pay_day: int | None,
    ref: datetime | None = None,
    max_daily_plan: float | None = None,
) -> TodayPosition:
    today_start, today_end = today_bounds_utc(tz_name)
    today_spent = transaction_repo.sum_today_non_lump(
        conn, chat_id, today_start, today_end
    )
    target = build_cycle_budget(
        conn, chat_id, tz_name, pay_day, max_daily_plan=max_daily_plan
    ).remaining_per_day(ref)
    return TodayPosition(
        today_spent=today_spent,
        target_day=target,
        remaining=target - today_spent,
        over=target > 0 and today_spent > target,
    )


def check_today_spend(
    conn: sqlite3.Connection,
    chat_id: int,
    tz_name: str,
    pay_day: int | None,
    *,
    new_amount: float,
    ref: datetime | None = None,
    max_daily_plan: float | None = None,
) -> SpendCheck:
    today_start, today_end = today_bounds_utc(tz_name)
    today_spent = transaction_repo.sum_today_non_lump(
        conn, chat_id, today_start, today_end
    )
    today_after = today_spent + new_amount

    target = build_cycle_budget(
        conn, chat_id, tz_name, pay_day, max_daily_plan=max_daily_plan
    ).remaining_per_day(ref)
    over = target > 0 and today_after > target
    by = max(0.0, today_after - target) if over else 0.0
    return SpendCheck(
        today_spent=today_spent,
        today_after=today_after,
        target_day=target,
        over=over,
        by=by,
    )
