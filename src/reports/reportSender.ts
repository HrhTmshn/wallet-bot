// A chart report: the charts as an album plus the AI advice. Shared by /chart
// and the auto-reports.
import type { Ai } from '../ai/index.ts';
import { buildAdvicePrompt } from '../ai/prompts.ts';
import { DAY } from '../core/clock.ts';
import { esc } from '../core/format.ts';
import { pyLen, pySum } from '../core/num.ts';
import { buildCycleBudget } from '../domain/budget.ts';
import type { Chat } from '../domain/models.ts';
import type { Period } from '../storage/schedule.ts';
import * as txRepo from '../storage/transactions.ts';
import { type Api, InputFile, type PhotoOptions } from '../telegram/api.ts';
import { asciiBreakdown, breakdownSpec, type ChartSpec, periodBounds, planSpec, type SplitRow } from './charts.ts';
import type { ChartRenderer } from './render.ts';

export interface ReportDeps {
  db: D1Database;
  api: Api;
  ai: Ai;
  charts: ChartRenderer;
  now: number;
}

const CAPTION_LIMIT = 1024; // Telegram's photo caption limit

// False when the period has no expenses (nothing sent).
export async function sendReport(d: ReportDeps, chat: Chat, period: Period, back: number): Promise<boolean> {
  const [start, end, label] = periodBounds(chat, period, back, d.now);
  const split = await txRepo.aggregateExpenseSplit(d.db, chat.id, start, end);
  if (!split.length) return false;

  const { chartTheme: theme, currency: cur, hideAmounts: hide } = chat;
  const specs: ChartSpec[] = [breakdownSpec(split, cur, `Расходы по категориям (${label})`, theme)];
  const plan = await planSpec(d.db, chat, start, end, `Дневной план и факт (${label})`, theme, d.now);
  if (plan) specs.push(plan);

  const advice = await adviceFor(d, chat, period, await advicePayload(d.db, chat, period, back, [start, end, label], split, d.now));
  let caption: string | null = null;
  const parse: PhotoOptions['parse_mode'] = hide ? 'HTML' : undefined;
  if (advice) caption = hide ? `🧮 <tg-spoiler>${esc(advice)}</tg-spoiler>` : '🧮 ' + advice;
  const inline = caption !== null && pyLen(caption) <= CAPTION_LIMIT ? caption : undefined;

  const chatId = chat.telegramChatId;
  let pngs: Uint8Array[] | null = null;
  try {
    pngs = await d.charts(specs);
  } catch (e) {
    console.error(`charts not drawn for chat=${chat.id}, sending text:`, e);
  }
  if (!pngs) {
    const text = `📊 Расходы по категориям (${label})\n` + asciiBreakdown(split, cur);
    await d.api.sendMessage(chatId, hide ? `<tg-spoiler>${esc(text)}</tg-spoiler>` : text, hide ? { parse_mode: 'HTML' } : {});
    if (caption) await d.api.sendMessage(chatId, caption, parse ? { parse_mode: parse } : {});
    return true;
  }
  const first: PhotoOptions = { has_spoiler: hide, caption: inline, parse_mode: parse };
  if (pngs.length === 1) {
    await d.api.sendPhoto(chatId, new InputFile(pngs[0]!, 'chart.png'), first);
  } else {
    await d.api.sendMediaGroup(
      chatId,
      pngs.map((png, i) => ({ media: new InputFile(png, `chart${i}.png`), opts: i === 0 ? first : { has_spoiler: hide } })),
    );
  }
  // Advice longer than a caption goes as its own message.
  if (caption && inline === undefined) await d.api.sendMessage(chatId, caption, parse ? { parse_mode: parse } : {});
  return true;
}

// What the AI gets: the period's figures and every expense note.
export async function advicePayload(
  db: D1Database,
  chat: Chat,
  period: Period,
  back: number,
  [start, end, label]: [number, number, string],
  split: SplitRow[],
  now: number,
): Promise<string> {
  let extra = {};
  if (back === 0) {
    // the "current" balance and plan only make sense for the current period
    const budget = await buildCycleBudget(db, chat.id, chat.timezone, chat.payDay, now, chat.maxDailyPlan);
    extra = { walletBalance: budget.walletBalance, dailyPlan: budget.remainingPerDay(now) };
    if (period === 'month') {
      extra = { ...extra, income: budget.incomeTotal, saved: budget.savingTotal, availableDaily: budget.availableForDaily };
    }
  }
  return buildAdvicePrompt(label, period, chat.currency, {
    spentDaily: pySum(split.map((r) => r[1])),
    spentLump: pySum(split.map((r) => r[2])),
    days: Math.max(1, Math.floor((end - start) / DAY)),
    notes: await txRepo.aggregateNotesForAdvice(db, chat.id, start, end),
    ...extra,
  });
}

async function adviceFor(d: ReportDeps, chat: Chat, period: Period, payload: string): Promise<string | null> {
  try {
    return await d.ai.advise(payload);
  } catch (e) {
    console.error(`advice failed for chat=${chat.id} period=${period}:`, e);
    return null;
  }
}
