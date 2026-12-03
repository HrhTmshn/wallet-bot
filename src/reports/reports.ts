// Texts of /day /week /month /balance /savings.
import { cycleBounds, ddmm, ddmmyyyy, monthYear, toLocal, todayBounds, weekBounds } from '../core/clock.ts';
import { esc, hideMoney, money, NBSP } from '../core/format.ts';
import { fixed2, pySum } from '../core/num.ts';
import { buildCycleBudget, type CycleBudget, todayPosition, type TodayPosition } from '../domain/budget.ts';
import type { Chat, TxKind } from '../domain/models.ts';
import * as txRepo from '../storage/transactions.ts';

const KIND_LABELS: Record<TxKind, string> = {
  income: '💰 Доходы',
  expense: '💸 Расходы',
  saving: '🐷 Накопления',
  withdrawal: '💵 Возвраты',
};

function budgetFor(db: D1Database, chat: Chat, now: number): Promise<CycleBudget> {
  return buildCycleBudget(db, chat.id, chat.timezone, chat.payDay, now, chat.maxDailyPlan);
}

function positionFor(db: D1Database, chat: Chat, now: number): Promise<TodayPosition> {
  return todayPosition(db, chat.id, chat.timezone, chat.payDay, now, chat.maxDailyPlan);
}

export async function renderDay(db: D1Database, chat: Chat, now: number): Promise<string> {
  const [start, end] = todayBounds(chat.timezone, now);
  const header = `📅 Сегодня, ${ddmmyyyy(toLocal(now, chat.timezone))}`;
  const [expense, position] = await Promise.all([
    renderPeriodExpense(db, chat, start, end, header),
    positionFor(db, chat, now),
  ]);
  const todayBlock = renderTodayBlock(position, chat.currency, chat.hideAmounts);
  return todayBlock ? `${expense}\n\n${todayBlock}` : expense;
}

export async function renderWeek(db: D1Database, chat: Chat, now: number): Promise<string> {
  const [start, end] = weekBounds(chat.timezone, now);
  const header =
    `📆 Неделя ${ddmm(toLocal(start, chat.timezone))}${NBSP}—${NBSP}` + ddmm(toLocal(end, chat.timezone));
  return renderPeriodExpense(db, chat, start, end, header);
}

export async function renderMonth(db: D1Database, chat: Chat, now: number): Promise<string> {
  const [start, end] = cycleBounds(chat.timezone, chat.payDay, now);
  const header = cycleHeader(chat, start, end, '🗓');
  const [overview, budget] = await Promise.all([
    renderPeriodOverview(db, chat, start, end, header),
    budgetFor(db, chat, now),
  ]);
  const block = renderBudgetBlock(budget, chat.currency, chat.hideAmounts, now, {
    showBreakdown: false,
    showSavings: !chat.hideSavings,
  });
  return `${overview}\n\n${block}`;
}

export async function renderBalance(db: D1Database, chat: Chat, now: number): Promise<string> {
  const [budget, position] = await Promise.all([budgetFor(db, chat, now), positionFor(db, chat, now)]);
  const header = cycleHeader(chat, budget.periodStart, budget.periodEnd, '💼 Баланс');
  const body = renderBudgetBlock(budget, chat.currency, chat.hideAmounts, now, {
    showDailyPlan: false,
    showSavings: !chat.hideSavings,
  });
  const parts = [`${header}\n\n${body}`];
  const todayBlock = renderTodayBlock(position, chat.currency, chat.hideAmounts);
  if (todayBlock) parts.push(todayBlock);
  return parts.join('\n\n');
}

export async function renderSavings(db: D1Database, chat: Chat, now: number): Promise<string> {
  const budget = await budgetFor(db, chat, now);
  return renderSavingsBlock(budget, chat.currency, chat.hideAmounts);
}

export function cycleHeader(chat: Chat, start: number, end: number, prefix: string): string {
  const startLocal = toLocal(start, chat.timezone);
  if (chat.payDay === null) return `${prefix} ${monthYear(startLocal)}`;
  // Newline gives a clean wrap point on narrow phones; NBSP keeps the dates together.
  return `${prefix} цикл\n${ddmmyyyy(startLocal)}${NBSP}—${NBSP}${ddmmyyyy(toLocal(end, chat.timezone))}`;
}

async function renderPeriodExpense(db: D1Database, chat: Chat, start: number, end: number, header: string): Promise<string> {
  const byCat = await txRepo.aggregateByCategory(db, chat.id, start, end, 'expense');
  if (byCat.length === 0) return `${header}\n\nРасходов нет.`;
  const total = pySum(byCat.map((c) => c.total));
  const hide = chat.hideAmounts;
  const lines = [header, '', `💸 Расходы: ${money(total, chat.currency, hide)}`, ''];
  for (const c of byCat) lines.push(`• ${esc(c.name)} — ${hideMoney(fixed2(c.total), hide)}`);
  return lines.join('\n');
}

async function renderPeriodOverview(db: D1Database, chat: Chat, start: number, end: number, header: string): Promise<string> {
  const byCat = await txRepo.aggregateByCategory(db, chat.id, start, end);
  if (byCat.length === 0) return `${header}\n\nЗа период пусто.`;

  const grouped = new Map<TxKind, [string, number][]>();
  const totals = new Map<TxKind, number>();
  for (const { name, kind, total } of byCat) {
    if (!grouped.has(kind)) grouped.set(kind, []);
    grouped.get(kind)!.push([name, total]);
    totals.set(kind, (totals.get(kind) ?? 0) + total);
  }

  const hide = chat.hideAmounts;
  const lines = [header];
  for (const kind of ['income', 'expense'] as const) {
    const items = grouped.get(kind);
    if (!items) continue;
    lines.push('', `${KIND_LABELS[kind]}: ${money(totals.get(kind)!, chat.currency, hide)}`);
    for (const [name, amount] of items) lines.push(`• ${esc(name)} — ${hideMoney(fixed2(amount), hide)}`);
  }

  const saving = totals.get('saving') ?? 0;
  const withdrawal = totals.get('withdrawal') ?? 0;
  if (!chat.hideSavings && (saving > 0 || withdrawal > 0)) {
    lines.push('', '🐷 Копилка:');
    if (saving > 0) lines.push(`• Отложено: ${money(saving, chat.currency, hide)}`);
    if (withdrawal > 0) lines.push(`• Возврат: ${money(withdrawal, chat.currency, hide)}`);
  }
  return lines.join('\n');
}

export function renderTodayBlock(pos: TodayPosition, currency: string, hide: boolean): string {
  if (pos.targetDay <= 0) return '';
  const plan = money(pos.targetDay, currency, hide);
  const days = pos.daysLeft > 0 ? ` × ${pos.daysLeft} дн.` : '';
  const head = `📍 Сегодня: потрачено ${money(pos.todaySpent, currency, hide)}\n/ план ${plan}${days}`;
  if (pos.over) return `${head}\n⚠ Превышение плана на ${money(Math.abs(pos.remaining), currency, hide)}`;
  return `${head}\nОсталось на сегодня: ${money(pos.remaining, currency, hide)}`;
}

export function renderSavingsBlock(budget: CycleBudget, currency: string, hide: boolean): string {
  if (budget.savingsBalance <= 0 && budget.savingTotal <= 0 && budget.withdrawalTotal <= 0) {
    return '🐷 Накоплений пока нет.';
  }
  const lines = [`🐷 Накоплено всего: ${money(budget.savingsBalance, currency, hide)}`];
  if (budget.savingTotal > 0 || budget.withdrawalTotal > 0) {
    lines.push('', 'В этом цикле:');
    if (budget.savingTotal > 0) lines.push(`• Отложено: ${money(budget.savingTotal, currency, hide)}`);
    if (budget.withdrawalTotal > 0) lines.push(`• Возвращено: ${money(budget.withdrawalTotal, currency, hide)}`);
  }
  return lines.join('\n');
}

interface BudgetBlockOptions {
  showDailyPlan?: boolean;
  showBreakdown?: boolean;
  showSavings?: boolean;
}

export function renderBudgetBlock(
  budget: CycleBudget,
  currency: string,
  hide: boolean,
  now: number,
  { showDailyPlan = true, showBreakdown = true, showSavings = true }: BudgetBlockOptions = {},
): string {
  const daysLeft = budget.daysRemaining(now);
  const dailySpent = budget.expenseTotal - budget.lumpTotal;
  const lines = [`💰 Кошелёк: ${money(budget.walletBalance, currency, hide)}`];
  if (showSavings && budget.savingsBalance > 0) {
    lines.push(`🐷 Накоплено: ${money(budget.savingsBalance, currency, hide)}`);
  }

  if (showBreakdown) {
    lines.push('', 'В этом цикле:', `• Доход: +${money(budget.incomeTotal, currency, hide)}`);
    if (showSavings && (budget.savingTotal > 0 || budget.withdrawalTotal > 0)) {
      lines.push('• Копилка:');
      if (budget.savingTotal > 0) lines.push(`   – Отложено: ${money(budget.savingTotal, currency, hide)}`);
      if (budget.withdrawalTotal > 0) lines.push(`   – Возвращено: ${money(budget.withdrawalTotal, currency, hide)}`);
    }
    if (budget.lumpTotal > 0 || dailySpent > 0) {
      lines.push('• Траты:');
      if (budget.lumpTotal > 0) lines.push(`   – Разовые: ${money(budget.lumpTotal, currency, hide)}`);
      if (dailySpent > 0) lines.push(`   – Ежедневные: ${money(dailySpent, currency, hide)}`);
    }
  }

  if (showDailyPlan) {
    lines.push('');
    if (daysLeft > 0) {
      let line = `На день: ${money(budget.remainingPerDay(now), currency, hide)} × ${daysLeft} дн.`;
      const raw = Math.max(0, budget.walletBalance) / daysLeft;
      if (budget.maxDailyPlan !== null && raw > budget.maxDailyPlan + 1e-9) {
        line += `\n(ограничено лимитом ${money(budget.maxDailyPlan, currency, hide)})`;
      }
      lines.push(line);
    } else {
      lines.push('Цикл завершён.');
    }
  }
  return lines.join('\n');
}
