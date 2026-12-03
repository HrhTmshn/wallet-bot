// Report charts: expense breakdown (daily / one-off) and daily plan vs actual.
// Data is gathered here into a ChartSpec; svg*() draws it with the same layout
// the original Pillow charts had, render.ts turns the SVG into a PNG.
import { cycleBounds, DAY, ddmm, fromLocal, type LocalTime, toLocal } from '../core/clock.ts';
import { esc } from '../core/format.ts';
import { fixed0, groupedInt, pyRound, pySlice, pySum } from '../core/num.ts';
import type { Chat } from '../domain/models.ts';
import type { Period } from '../storage/schedule.ts';
import * as txRepo from '../storage/transactions.ts';

export type SplitRow = [name: string, daily: number, lump: number];
export type EventColor = 'income' | 'save' | 'withdraw';
export type ChartEvent = [text: string, color: EventColor];

export type ChartSpec =
  | { chart: 'breakdown'; title: string; theme: string; currency: string; rows: SplitRow[] }
  | {
      chart: 'plan';
      title: string;
      theme: string;
      days: string[]; // dd.mm, only the days up to today
      plan: number[];
      actual: number[];
      events: [day: number, events: ChartEvent[]][];
    };

// Calendar date shifted by n days.
function shift(l: { year: number; month: number; day: number }, n: number): LocalTime {
  const d = new Date(Date.UTC(l.year, l.month - 1, l.day + n));
  return { year: d.getUTCFullYear(), month: d.getUTCMonth() + 1, day: d.getUTCDate(), hour: 0, minute: 0, second: 0, weekday: (d.getUTCDay() + 6) % 7 };
}

const dayNumber = (l: { year: number; month: number; day: number }) => Date.UTC(l.year, l.month - 1, l.day) / DAY;

// Longest walk back through pay cycles (100 years); older periods are empty anyway.
const MAX_BACK_CYCLES = 1200;

// Period bounds plus the local label; back = how many periods back.
export function periodBounds(chat: Chat, period: Period, back: number, now: number): [number, number, string] {
  const tz = chat.timezone;
  const local = toLocal(now, tz);
  back = Math.max(0, back);
  let start: number, end: number;
  if (period === 'day') {
    const d = shift(local, -back);
    const n = shift(d, 1);
    [start, end] = [fromLocal(tz, d.year, d.month, d.day), fromLocal(tz, n.year, n.month, n.day)];
  } else if (period === 'week') {
    const s = shift(local, -local.weekday - 7 * back);
    const e = shift(s, 7);
    [start, end] = [fromLocal(tz, s.year, s.month, s.day), fromLocal(tz, e.year, e.month, e.day)];
  } else if (chat.payDay === null) {
    const idx = local.year * 12 + (local.month - 1) - back;
    const y = Math.floor(idx / 12);
    const m = idx - y * 12 + 1;
    const [ny, nm] = m === 12 ? [y + 1, 1] : [y, m + 1];
    [start, end] = [fromLocal(tz, y, m, 1), fromLocal(tz, ny, nm, 1)];
  } else {
    [start, end] = cycleBounds(tz, chat.payDay, now);
    for (let i = 0; i < Math.min(back, MAX_BACK_CYCLES); i++) [start, end] = cycleBounds(tz, chat.payDay, start - DAY);
  }
  const sl = ddmm(toLocal(start, tz));
  const el = ddmm(toLocal(end - 1000, tz));
  return [start, end, period === 'day' ? sl : `${sl} – ${el}`];
}

export function breakdownSpec(rows: SplitRow[], currency: string, title: string, theme: string): ChartSpec {
  return { chart: 'breakdown', title, theme, currency, rows };
}

const TOL = 0.15; // "on plan" tolerance for the neutral colour

// Daily plan vs actual; null when fewer than two days have passed (no trend).
export async function planSpec(
  db: D1Database,
  chat: Chat,
  start: number,
  end: number,
  title: string,
  theme: string,
  now: number,
): Promise<ChartSpec | null> {
  const tz = chat.timezone;
  const sl = toLocal(start, tz);
  const el = toLocal(end - 1000, tz);
  const totalDays = Math.max(1, dayNumber(el) - dayNumber(sl) + 1);
  const days = Array.from({ length: totalDays }, (_, i) => shift(sl, i));
  const today = dayNumber(toLocal(now, tz));

  const past = days.filter((d) => dayNumber(d) <= today);
  const [balances, txs] = await Promise.all([
    txRepo.walletBalancesAt(db, chat.id, past.map((d) => fromLocal(tz, d.year, d.month, d.day, 23, 59, 59))),
    txRepo.listInPeriod(db, chat.id, start, end),
  ]);
  const exp = new Map<number, number>();
  const inc = new Map<number, number>();
  const sav = new Map<number, number>(); // saving minus withdrawal for the day
  const add = (m: Map<number, number>, k: number, v: number) => m.set(k, (m.get(k) ?? 0) + v);
  for (const tx of txs) {
    const day = dayNumber(toLocal(tx.occurredAt, tz));
    if (tx.kind === 'expense' && !tx.isLumpSum) add(exp, day, tx.amount);
    else if (tx.kind === 'income') add(inc, day, tx.amount);
    else if (tx.kind === 'saving') add(sav, day, tx.amount);
    else if (tx.kind === 'withdrawal') add(sav, day, -tx.amount);
  }

  const cycleEnd = dayNumber(toLocal(end, tz));
  const plan: number[] = [];
  const actual: number[] = [];
  let ti = -1;
  for (const [i, day] of days.entries()) {
    if (dayNumber(day) > today) continue;
    ti = i;
    const balance = balances[plan.length]!;
    const daysLeft = Math.max(1, cycleEnd - dayNumber(day));
    let p = Math.max(0, balance) / daysLeft;
    if (chat.maxDailyPlan !== null) p = Math.min(p, chat.maxDailyPlan);
    plan.push(p);
    actual.push(exp.get(dayNumber(day)) ?? 0);
  }

  const events: [number, ChartEvent[]][] = [];
  for (let i = 0; i <= ti; i++) {
    const day = dayNumber(days[i]!);
    const ev: ChartEvent[] = [];
    const income = inc.get(day);
    if (income) ev.push([`↑ +${groupedInt(income)}`, 'income']);
    const s = sav.get(day);
    if (s) ev.push(s > 0 ? [`↓ −${groupedInt(s)}`, 'save'] : [`↑ +${groupedInt(-s)}`, 'withdraw']);
    if (ev.length) events.push([i, ev]);
  }
  if (ti < 1) return null;
  return { chart: 'plan', title, theme, days: days.slice(0, ti + 1).map(ddmm), plan, actual, events };
}

// Exact text breakdown by category, used when a chart can't be drawn.
export function asciiBreakdown(rows: SplitRow[], currency: string, width = 10): string {
  const total = pySum(rows.map(([, dl, lp]) => dl + lp)) || 1;
  return rows
    .map(([name, dl, lp]) => {
      const tot = dl + lp;
      const filled = pyRound((width * tot) / total);
      const bar = '█'.repeat(filled) + '·'.repeat(Math.max(0, width - filled));
      return `${name}: ${bar} ${fixed0((100 * tot) / total)}% (${groupedInt(tot)} ${currency})`;
    })
    .join('\n');
}

// ---------- drawing ----------

const THEMES: Record<string, { bg: string; ink: string; grid: string; muted: string }> = {
  light: { bg: '#ffffff', ink: '#212121', grid: '#e4e4e4', muted: '#8c8c8c' },
  dark: { bg: '#181a1b', ink: '#ebebeb', grid: '#373a3c', muted: '#969696' },
};
const DAILY_C = '#4285f4';
const LUMP_C = '#f59e23';
const GREEN = '#26ae60';
const RED = '#eb5046';
const GREY = '#aaaaaa';
const EVENT_C: Record<EventColor, string> = { income: '#4285f4', save: '#8e44ad', withdraw: '#1aa0a0' };
const LEGEND: ChartEvent[] = [['↑ доход', 'income'], ['↓ в копилку', 'save'], ['↑ из копилки', 'withdraw']];

const ASCENT = 1.069; // Noto Sans: the text box top is this far above the baseline
const DIGIT_W = 0.572; // Noto Sans advance widths, in em
const DOT_W = 0.268;

const n2 = (v: number) => String(Math.round(v * 100) / 100);

function text(x: number, y: number, s: string, size: number, fill: string, bold = false, anchor = 'start'): string {
  return (
    `<text x="${n2(x)}" y="${n2(y + size * ASCENT)}" font-size="${size}" font-weight="${bold ? 700 : 400}" ` +
    `fill="${fill}" text-anchor="${anchor}">${esc(s)}</text>`
  );
}

const svgOpen = (w: number, h: number, bg: string) =>
  `<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}" font-family="Noto Sans" xml:space="preserve">` +
  `<rect width="${w}" height="${h}" fill="${bg}"/>`;

export function svgBreakdown(spec: Extract<ChartSpec, { chart: 'breakdown' }>): string {
  const t = THEMES[spec.theme] ?? THEMES.light!;
  const rows = spec.rows;
  const W = 920;
  const H = 120 + 56 * rows.length + 20;
  const out = [
    svgOpen(W, H, t.bg),
    text(40, 26, spec.title, 26, t.ink, true),
    `<rect x="40" y="74" width="20" height="16" rx="4" fill="${DAILY_C}"/>`,
    text(66, 72, 'ежедневные', 14, t.ink),
    `<rect x="200" y="74" width="20" height="16" rx="4" fill="${LUMP_C}"/>`,
    text(226, 72, 'разовые', 14, t.ink),
  ];
  const totals = rows.map(([, dl, lp]) => dl + lp);
  const total = pySum(totals) || 1;
  const mx = Math.max(...totals) || 1;
  const x0 = 240;
  const barMax = W - x0 - 190;
  let y = 112;
  for (const [name, dl, lp] of rows) {
    const tot = dl + lp;
    out.push(text(40, y + 9, pySlice(name, 20), 18, t.ink));
    const wtot = Math.trunc((barMax * tot) / mx);
    const wd = tot ? Math.trunc((wtot * dl) / tot) : 0;
    if (wd > 0) out.push(`<rect x="${x0}" y="${y}" width="${wd}" height="36" fill="${DAILY_C}"/>`);
    if (wtot - wd > 0) out.push(`<rect x="${x0 + wd}" y="${y}" width="${wtot - wd}" height="36" fill="${LUMP_C}"/>`);
    const label = `${groupedInt(tot)} ${spec.currency}  ·  ${fixed0((100 * tot) / total)}%`;
    out.push(text(x0 + wtot + 12, y + 8, label, 17, t.ink, true));
    y += 56;
  }
  out.push('</svg>');
  return out.join('');
}

function legend(x: number, y: number): string {
  const spans = LEGEND.map(([s, c], i) => `<tspan${i ? ' dx="18"' : ''} fill="${EVENT_C[c]}">${esc(s)}</tspan>`);
  return `<text x="${x}" y="${n2(y + 12 * ASCENT)}" font-size="12" font-weight="700">${spans.join('')}</text>`;
}

export function svgPlan(spec: Extract<ChartSpec, { chart: 'plan' }>): string {
  const t = THEMES[spec.theme] ?? THEMES.light!;
  const W = 960;
  const H = 560;
  const [L, R, T, Bm] = [90, W - 40, 100, H - 120];
  const { days, plan, actual } = spec;
  const m = days.length;
  const ymax = Math.max(...plan, ...actual, 1) * 1.15;
  const py = (v: number) => Bm - ((Bm - T) * v) / ymax;
  const out = [
    svgOpen(W, H, t.bg),
    text(40, 22, spec.title, 26, t.ink, true),
    text(40, 56, 'линия — план/день,  столбик — факт (красн>плана, серый≈, зелён<)', 13, t.muted),
  ];
  for (let g = 0; g < 6; g++) {
    const v = (ymax * g) / 5;
    const yy = py(v);
    out.push(`<line x1="${L}" y1="${n2(yy)}" x2="${R}" y2="${n2(yy)}" stroke="${t.grid}"/>`);
    out.push(text(10, yy - 8, groupedInt(v), 13, t.muted));
  }
  const bw = (R - L) / m;
  const inline = m <= 10;
  const useDdmm = bw >= 13 * (4 * DIGIT_W + DOT_W) + 4; // otherwise just the day (the month is in the title)
  const events = new Map(spec.events);
  for (let i = 0; i < m; i++) {
    const x = L + bw * i + bw * 0.25;
    const [p, a] = [plan[i]!, actual[i]!];
    const col = p > 0 && Math.abs(a - p) <= TOL * p ? GREY : a > p ? RED : GREEN;
    out.push(`<rect x="${n2(x)}" y="${n2(py(a))}" width="${n2(bw * 0.5)}" height="${n2(Bm - py(a))}" fill="${col}"/>`);
    const cx = L + bw * i + bw * 0.5;
    out.push(text(cx, Bm + 8, useDdmm ? days[i]! : days[i]!.slice(0, 2), 13, t.ink, false, 'middle'));
    if (inline) {
      let line = Bm + 30;
      for (const [s, c] of events.get(i) ?? []) {
        out.push(text(cx - 42, line, s, 12, EVENT_C[c], true));
        line += 18;
      }
    }
  }
  const pts = plan.map((v, i) => `${n2(L + bw * i + bw * 0.5)},${n2(py(v))}`);
  if (pts.length > 1) {
    out.push(`<polyline points="${pts.join(' ')}" fill="none" stroke="${EVENT_C.income}" stroke-width="3" stroke-linejoin="round"/>`);
  }
  for (const p of pts) {
    const [x, y] = p.split(',');
    out.push(`<circle cx="${x}" cy="${y}" r="4" fill="${EVENT_C.income}"/>`);
  }
  if (inline) {
    out.push(legend(L, H - 24));
  } else {
    out.push(legend(L, H - 46));
    const items = spec.events.slice(0, 6);
    if (items.length) {
      const muted = (s: string) => `<tspan fill="${t.muted}" font-weight="400">${esc(s)}</tspan>`;
      const parts = [muted('события: ')];
      items.forEach(([i, ev], k) => {
        if (k) parts.push(muted('  ·  '));
        parts.push(muted(days[i]! + ' '));
        for (const [s, c] of ev) parts.push(`<tspan fill="${EVENT_C[c]}">${esc(s + ' ')}</tspan>`);
      });
      out.push(`<text x="${L}" y="${n2(H - 24 + 12 * ASCENT)}" font-size="12" font-weight="700">${parts.join('')}</text>`);
    }
  }
  out.push('</svg>');
  return out.join('');
}

export function svgFor(spec: ChartSpec): string {
  return spec.chart === 'breakdown' ? svgBreakdown(spec) : svgPlan(spec);
}
