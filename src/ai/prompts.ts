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
