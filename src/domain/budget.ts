import { cycleBounds, DAY, todayBounds } from '../core/clock.ts';
import * as txRepo from '../storage/transactions.ts';
import type { TxKind } from './models.ts';

export class CycleBudget {
  constructor(
    readonly periodStart: number,
    readonly periodEnd: number,
    readonly incomeTotal: number,
    readonly savingTotal: number,
    readonly expenseTotal: number,
    readonly lumpTotal: number,
    readonly withdrawalTotal: number,
    readonly walletBalance: number,
    readonly savingsBalance: number,
    readonly maxDailyPlan: number | null,
  ) {}

  get available(): number {
    return this.incomeTotal - this.savingTotal;
  }

  get availableForDaily(): number {
    return this.available - this.lumpTotal;
  }

  get remaining(): number {
    return this.available - this.expenseTotal;
  }

  daysInPeriod(): number {
    return Math.max(1, Math.floor((this.periodEnd - this.periodStart) / DAY));
  }

  daysRemaining(now: number): number {
    if (now >= this.periodEnd) return 0;
    return Math.max(1, Math.ceil((this.periodEnd - now) / 1000 / 86400));
  }

  remainingPerDay(now: number): number {
    const daysLeft = this.daysRemaining(now);
    if (daysLeft === 0) return 0;
    let plan = Math.max(0, this.walletBalance) / daysLeft;
    if (this.maxDailyPlan !== null) plan = Math.min(plan, this.maxDailyPlan);
    return plan;
  }
}

export async function buildCycleBudget(
  db: D1Database,
  chatId: number,
  tz: string,
  payDay: number | null,
  now: number,
  maxDailyPlan: number | null = null,
): Promise<CycleBudget> {
  const [start, end] = cycleBounds(tz, payDay, now);
  const [totals, lump, all] = await Promise.all([
    txRepo.sumByKind(db, chatId, start, end),
    txRepo.sumLumpInPeriod(db, chatId, start, end),
    txRepo.sumByKindAll(db, chatId),
  ]);
  const a = (k: TxKind) => all[k] ?? 0;
  const walletBalance = a('income') - a('saving') - a('expense') + a('withdrawal');
  const savingsBalance = a('saving') - a('withdrawal');
  return new CycleBudget(
    start,
    end,
    totals.income ?? 0,
    totals.saving ?? 0,
    totals.expense ?? 0,
    lump,
    totals.withdrawal ?? 0,
    walletBalance,
    savingsBalance,
    maxDailyPlan,
  );
}

export interface TodayPosition {
  todaySpent: number;
  targetDay: number;
  remaining: number;
  over: boolean;
  daysLeft: number;
}

export async function todayPosition(
  db: D1Database,
  chatId: number,
  tz: string,
  payDay: number | null,
  now: number,
  maxDailyPlan: number | null = null,
): Promise<TodayPosition> {
  const [start, end] = todayBounds(tz, now);
  const [todaySpent, budget] = await Promise.all([
    txRepo.sumTodayNonLump(db, chatId, start, end),
    buildCycleBudget(db, chatId, tz, payDay, now, maxDailyPlan),
  ]);
  const target = budget.remainingPerDay(now);
  return {
    todaySpent,
    targetDay: target,
    remaining: target - todaySpent,
    over: target > 0 && todaySpent > target,
    daysLeft: budget.daysRemaining(now),
  };
}

export interface SpendCheck {
  todaySpent: number;
  todayAfter: number;
  targetDay: number;
  over: boolean;
  by: number;
}

export async function checkTodaySpend(
  db: D1Database,
  chatId: number,
  tz: string,
  payDay: number | null,
  newAmount: number,
  now: number,
  maxDailyPlan: number | null = null,
): Promise<SpendCheck> {
  const [start, end] = todayBounds(tz, now);
  const [todaySpent, budget] = await Promise.all([
    txRepo.sumTodayNonLump(db, chatId, start, end),
    buildCycleBudget(db, chatId, tz, payDay, now, maxDailyPlan),
  ]);
  const todayAfter = todaySpent + newAmount;
  const target = budget.remainingPerDay(now);
  const over = target > 0 && todayAfter > target;
  return {
    todaySpent,
    todayAfter,
    targetDay: target,
    over,
    by: over ? Math.max(0, todayAfter - target) : 0,
  };
}

// Money doesn't appear out of thin air: neither the wallet nor savings may go negative.
const NEG_EPS = 0.005; // half a kopeck, so float noise doesn't cause false blocks

export function kindDelta(kind: TxKind, amount: number): [wallet: number, savings: number] {
  switch (kind) {
    case 'income':
      return [amount, 0];
    case 'expense':
      return [-amount, 0];
    case 'saving':
      return [-amount, amount];
    case 'withdrawal':
      return [amount, -amount];
  }
}

export interface ConservationCheck {
  ok: boolean;
  walletAfter: number;
  savingsAfter: number;
  violated: 'wallet' | 'savings' | null;
  walletBase: number;
  savingsBase: number;
}

// `replace` is for editing an existing transaction: its previous contribution
// is taken out of the base first, then the new one is applied.
export async function checkConservation(
  db: D1Database,
  chatId: number,
  tz: string,
  payDay: number | null,
  items: [TxKind, number][],
  now: number,
  replace?: [TxKind, number],
): Promise<ConservationCheck> {
  const budget = await buildCycleBudget(db, chatId, tz, payDay, now);
  const curW = budget.walletBalance;
  const curS = budget.savingsBalance;
  let wallet = curW;
  let savings = curS;
  if (replace) {
    const [dw, ds] = kindDelta(...replace);
    wallet -= dw;
    savings -= ds;
  }
  const baseW = wallet;
  const baseS = savings;
  for (const [kind, amount] of items) {
    const [dw, ds] = kindDelta(kind, amount);
    wallet += dw;
    savings += ds;
  }
  // Blame only a balance the operation pushes further down than it is now:
  // an already negative balance must not block unrelated operations.
  const walletBad = wallet < -NEG_EPS && wallet < curW - NEG_EPS;
  const savingsBad = savings < -NEG_EPS && savings < curS - NEG_EPS;
  const violated = walletBad ? 'wallet' : savingsBad ? 'savings' : null;
  return { ok: violated === null, walletAfter: wallet, savingsAfter: savings, violated, walletBase: baseW, savingsBase: baseS };
}

// Upper bound on the amount that keeps both balances >= 0; null = no bound.
export function maxEditableAmount(baseWallet: number, baseSavings: number, kind: TxKind): number | null {
  if (kind === 'expense' || kind === 'saving') return Math.max(0, baseWallet);
  if (kind === 'withdrawal') return Math.max(0, baseSavings);
  return null;
}
