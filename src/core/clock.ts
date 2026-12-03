// Calendar math in the chat's time zone. Instants are epoch milliseconds (UTC).
import { pad2 } from './num.ts';

const DAY_MS = 86_400_000;

export interface LocalTime {
  year: number;
  month: number; // 1-12
  day: number;
  hour: number;
  minute: number;
  second: number;
  weekday: number; // Monday = 0, like Python
}

const formatters = new Map<string, Intl.DateTimeFormat>();

function formatter(tz: string): Intl.DateTimeFormat {
  let f = formatters.get(tz);
  if (!f) {
    f = new Intl.DateTimeFormat('en-US', {
      timeZone: tz,
      hourCycle: 'h23',
      year: 'numeric',
      month: 'numeric',
      day: 'numeric',
      hour: 'numeric',
      minute: 'numeric',
      second: 'numeric',
    });
    formatters.set(tz, f);
  }
  return f;
}

export function toLocal(ms: number, tz: string): LocalTime {
  const parts: Record<string, number> = {};
  for (const p of formatter(tz).formatToParts(new Date(ms))) {
    if (p.type !== 'literal') parts[p.type] = Number(p.value);
  }
  const year = parts.year!, month = parts.month!, day = parts.day!;
  const weekday = (new Date(Date.UTC(year, month - 1, day)).getUTCDay() + 6) % 7;
  return { year, month, day, hour: parts.hour!, minute: parts.minute!, second: parts.second!, weekday };
}

function offsetAt(ms: number, tz: string): number {
  const l = toLocal(ms, tz);
  const wall = Date.UTC(l.year, l.month - 1, l.day, l.hour, l.minute, l.second);
  return wall - Math.floor(ms / 1000) * 1000;
}

// Local wall time -> instant, resolved like Python zoneinfo with fold=0:
// an ambiguous time takes the first occurrence, a skipped one the earlier offset.
export function fromLocal(tz: string, year: number, month: number, day: number, hour = 0, minute = 0, second = 0): number {
  const wall = Date.UTC(year, month - 1, day, hour, minute, second);
  const early = offsetAt(wall - 2 * DAY_MS, tz);
  const late = offsetAt(wall + 2 * DAY_MS, tz);
  const valid = [...new Set([early, late])]
    .filter((off) => offsetAt(wall - off, tz) === off)
    .sort((a, b) => b - a);
  const off = valid[0] ?? early;
  return wall - off;
}

export function daysInMonth(year: number, month: number): number {
  return new Date(Date.UTC(year, month, 0)).getUTCDate();
}

// Calendar date shifted by n days (no time zone involved).
function addDays(year: number, month: number, day: number, n: number): [number, number, number] {
  const d = new Date(Date.UTC(year, month - 1, day + n));
  return [d.getUTCFullYear(), d.getUTCMonth() + 1, d.getUTCDate()];
}

export type Bounds = [start: number, end: number];

export function todayBounds(tz: string, now: number): Bounds {
  const l = toLocal(now, tz);
  const [y, m, d] = addDays(l.year, l.month, l.day, 1);
  return [fromLocal(tz, l.year, l.month, l.day), fromLocal(tz, y, m, d)];
}

export function weekBounds(tz: string, now: number): Bounds {
  const l = toLocal(now, tz);
  const [sy, sm, sd] = addDays(l.year, l.month, l.day, -l.weekday);
  const [ey, em, ed] = addDays(sy, sm, sd, 7);
  return [fromLocal(tz, sy, sm, sd), fromLocal(tz, ey, em, ed)];
}

export function monthBounds(tz: string, now: number): Bounds {
  const l = toLocal(now, tz);
  const [ny, nm] = l.month === 12 ? [l.year + 1, 1] : [l.year, l.month + 1];
  return [fromLocal(tz, l.year, l.month, 1), fromLocal(tz, ny, nm, 1)];
}

function payDayMidnight(tz: string, year: number, month: number, payDay: number): number {
  return fromLocal(tz, year, month, Math.min(payDay, daysInMonth(year, month)));
}

export function cycleBounds(tz: string, payDay: number | null, now: number): Bounds {
  if (payDay === null) return monthBounds(tz, now);
  const l = toLocal(now, tz);
  const effective = Math.min(payDay, daysInMonth(l.year, l.month));
  const next: [number, number] = l.month === 12 ? [l.year + 1, 1] : [l.year, l.month + 1];
  const prev: [number, number] = l.month === 1 ? [l.year - 1, 12] : [l.year, l.month - 1];
  const [start, end] = l.day >= effective ? [[l.year, l.month], next] : [prev, [l.year, l.month]];
  return [payDayMidnight(tz, start[0]!, start[1]!, payDay), payDayMidnight(tz, end[0]!, end[1]!, payDay)];
}

// Stored timestamp format: Python isoformat(timespec="seconds") in UTC.
export function toIso(ms: number): string {
  const d = new Date(ms);
  return (
    `${d.getUTCFullYear()}-${pad2(d.getUTCMonth() + 1)}-${pad2(d.getUTCDate())}` +
    `T${pad2(d.getUTCHours())}:${pad2(d.getUTCMinutes())}:${pad2(d.getUTCSeconds())}+00:00`
  );
}

export function parseIso(s: string): number {
  return Date.parse(s);
}

export function ddmm(l: LocalTime): string {
  return `${pad2(l.day)}.${pad2(l.month)}`;
}

export function ddmmyyyy(l: LocalTime): string {
  return `${pad2(l.day)}.${pad2(l.month)}.${l.year}`;
}

const MONTHS_EN = [
  'January', 'February', 'March', 'April', 'May', 'June',
  'July', 'August', 'September', 'October', 'November', 'December',
];

// strftime('%B %Y') as the original bot printed it (C locale).
export function monthYear(l: LocalTime): string {
  return `${MONTHS_EN[l.month - 1]} ${l.year}`;
}

export const DAY = DAY_MS;
