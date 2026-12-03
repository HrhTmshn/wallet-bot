// Auto-reports, run by the Worker's cron every minute: in each chat's time zone,
// is it time? Then the report for the closed period. report_sent_state keeps
// it to once a day.
import { daysInMonth, toIso, toLocal } from '../core/clock.ts';
import type { Chat } from '../domain/models.ts';
import * as schedule from '../storage/schedule.ts';
import { type ReportDeps, sendReport } from './reportSender.ts';

const dateKey = (l: { year: number; month: number; day: number }) => l.year * 10_000 + l.month * 100 + l.day;

// [fire, back]: whether to send now, and how many periods back the report covers.
export function shouldFire(
  chat: Chat,
  period: schedule.Period,
  hour: number,
  minute: number,
  now: number,
  lastSent: number | null,
): [boolean, number] {
  const local = toLocal(now, chat.timezone);
  if (local.hour < hour || (local.hour === hour && local.minute < minute)) return [false, 0];
  if (lastSent !== null && dateKey(toLocal(lastSent, chat.timezone)) >= dateKey(local)) return [false, 0]; // sent today
  if (period === 'day') return [true, 0]; // today
  if (period === 'week') return [local.weekday === 0, 1]; // Monday: the previous week
  if (period === 'month') {
    const payDay = chat.payDay || 1;
    return [local.day === Math.min(payDay, daysInMonth(local.year, local.month)), 1]; // pay day: the previous cycle
  }
  return [false, 0];
}

// At most one report per run: a Worker run on the free plan may make only 50
// database queries. Others that are due go out on the next minutes.
export async function runTick(d: ReportDeps): Promise<void> {
  for (const s of await schedule.allEnabled(d.db)) {
    if (s.chat.status !== 'active') continue;
    const [fire, back] = shouldFire(s.chat, s.period, s.hour, s.minute, d.now, s.lastSent);
    if (!fire) continue;
    // Marked before sending, so a run that gets killed can't send it again every minute.
    // The original bot also marked empty periods and failures.
    await schedule.setLastSent(d.db, s.chat.id, s.period, d.now);
    try {
      const sent = await sendReport(d, s.chat, s.period, back);
      console.log(`auto-report period=${s.period} chat=${s.chat.id} sent=${sent}`);
    } catch (e) {
      console.error(`auto-report failed chat=${s.chat.id} period=${s.period}:`, e);
    }
    return;
  }
}

// Unfinished previews, edits and searches older than a day (the original bot
// did this at every start).
export async function cleanup(db: D1Database, now: number): Promise<void> {
  const cutoff = toIso(now - 24 * 3_600_000);
  const tables = ['pending_extractions', 'pending_tx_edits', 'search_sessions', 'pending_searches'];
  const results = await db.batch(tables.map((t) => db.prepare(`DELETE FROM ${t} WHERE created_at < ?`).bind(cutoff)));
  const purged = results.map((r, i) => `${tables[i]}=${r.meta.changes}`).filter((s) => !s.endsWith('=0'));
  if (purged.length) console.log(`purged stale rows: ${purged.join(' ')}`);
}
