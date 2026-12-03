import { fixed0, pySum } from '../core/num.ts';
import { pyIsoformat } from '../core/pytime.ts';
import type { ChatContext } from './schemas.ts';

export { ADVICE_SYSTEM_PROMPT, RECEIPT_SYSTEM_PROMPT, SEARCH_SYSTEM_PROMPT, SYSTEM_PROMPT } from './promptTexts.ts';

function contextBlock(ctx: ChatContext): string {
  const cats = ctx.categories.length
    ? ctx.categories.map((c) => `- ${c.name} (${c.kind})`).join('\n')
    : '(пусто — все категории придётся предлагать как новые)';
  const parts = [`now_utc: ${pyIsoformat(ctx.nowUs)}`, `timezone: ${ctx.timezone}`, `currency: ${ctx.currency}`, '', `Категории чата:\n${cats}`];
  if (ctx.learnedMappings.length) {
    parts.push(
      '',
      'История соответствий (товар → категория, юзер уже клал так в этом чате):',
      ctx.learnedMappings.map(([note, cat]) => `- "${note}" → ${cat}`).join('\n'),
    );
  }
  return parts.join('\n');
}

export function buildUserPrompt(text: string, ctx: ChatContext): string {
  return `${contextBlock(ctx)}\n\nСообщение: ${text}`;
}

function notesBlock(ctx: ChatContext): string {
  if (!ctx.notes.length) return '';
  const lines = ctx.notes.map(([note, cat]) => `- "${note}" (${cat})`).join('\n');
  return `\n\nЗаметки чата (частые; бери точные написания подстрок отсюда, включая опечатки):\n${lines}`;
}

export function buildSearchPrompt(text: string, ctx: ChatContext): string {
  return `${contextBlock(ctx)}${notesBlock(ctx)}\n\nЗапрос поиска: ${text}`;
}

export function buildReceiptUserPrompt(ctx: ChatContext): string {
  return `${contextBlock(ctx)}\n\nРаспарси этот чек: каждая строка-товар → отдельная транзакция.`;
}

const PERIOD_RU: Record<string, string> = { day: 'день', week: 'неделя', month: 'месяц (цикл)' };

export interface AdviceFigures {
  spentDaily: number;
  spentLump: number;
  days: number;
  notes: [category: string, note: string, isLump: boolean, count: number, total: number][];
  income?: number | null;
  saved?: number | null;
  availableDaily?: number | null;
  walletBalance?: number | null;
  dailyPlan?: number | null;
}

export function buildAdvicePrompt(label: string, period: string, currency: string, f: AdviceFigures): string {
  const head = [
    `Тип отчёта: ${PERIOD_RU[period] ?? period} (${label}).`,
    `Потрачено за период: ${fixed0(f.spentDaily + f.spentLump)} ${currency} ` +
      `(ежедневные ${fixed0(f.spentDaily)}, разовые ${fixed0(f.spentLump)}).`,
  ];
  if (f.dailyPlan != null) head.push(`Текущий дневной план: ${fixed0(f.dailyPlan)} ${currency}.`);
  if (f.walletBalance != null) head.push(`Сейчас в кошельке: ${fixed0(f.walletBalance)} ${currency}.`);
  if (period === 'month' && f.income != null) {
    head.push(
      `За цикл: доход ${fixed0(f.income)}, отложено в копилку ${fixed0(f.saved || 0)}, ` +
        `доступно на ежедневные ${fixed0(f.availableDaily || 0)}, дней ${f.days}.`,
    );
  }
  const byCat = new Map<string, [string, boolean, number, number][]>();
  for (const [cat, note, lump, cnt, total] of f.notes) {
    if (!byCat.has(cat)) byCat.set(cat, []);
    byCat.get(cat)!.push([note, lump, cnt, total]);
  }
  const lines = ['', 'Разбивка расходов по категориям и заметкам:'];
  for (const [cat, items] of byCat) {
    lines.push(`[${cat}] всего ${fixed0(pySum(items.map((i) => i[3])))} ${currency}:`);
    for (const [note, lump, cnt, total] of items) {
      lines.push(`  - ${note}: ${fixed0(total)}${cnt > 1 ? ` x${cnt}` : ''}${lump ? ' (разовая)' : ''}`);
    }
  }
  return head.join('\n') + '\n' + lines.join('\n');
}
