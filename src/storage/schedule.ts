import { parseIso, toIso } from '../core/clock.ts';
import type { Chat } from '../domain/models.ts';
import { type ChatRow, rowToChat } from './chats.ts';

export const PERIODS = ['day', 'week', 'month'] as const;
export type Period = (typeof PERIODS)[number];

export function isPeriod(p: unknown): p is Period {
  return typeof p === 'string' && (PERIODS as readonly string[]).includes(p);
}

export async function setSchedule(db: D1Database, chatId: number, period: Period, hour: number, minute: number): Promise<void> {
  await db
    .prepare(
      `INSERT INTO report_schedule (chat_id, period, hour, minute, enabled)
       VALUES (?, ?, ?, ?, 1)
       ON CONFLICT(chat_id, period)
       DO UPDATE SET hour = excluded.hour, minute = excluded.minute, enabled = 1`,
    )
    .bind(chatId, period, hour, minute)
    .run();
}

export async function disable(db: D1Database, chatId: number, period: Period): Promise<void> {
  await db.prepare('DELETE FROM report_schedule WHERE chat_id = ? AND period = ?').bind(chatId, period).run();
}

export async function disableAll(db: D1Database, chatId: number): Promise<void> {
  await db.prepare('DELETE FROM report_schedule WHERE chat_id = ?').bind(chatId).run();
}

export async function listForChat(db: D1Database, chatId: number): Promise<[Period, number, number][]> {
  const { results } = await db
    .prepare('SELECT period, hour, minute FROM report_schedule WHERE chat_id = ? AND enabled = 1 ORDER BY period')
    .bind(chatId)
    .all<{ period: Period; hour: number; minute: number }>();
  return results.map((r) => [r.period, r.hour, r.minute]);
}

export interface ScheduledReport {
  chat: Chat;
  period: Period;
  hour: number;
  minute: number;
  lastSent: number | null;
}

// Every enabled schedule with its chat and last send, in one query.
export async function allEnabled(db: D1Database): Promise<ScheduledReport[]> {
  const { results } = await db
    .prepare(
      `SELECT c.*, s.period AS s_period, s.hour AS s_hour, s.minute AS s_minute, st.last_sent_at AS s_last
       FROM report_schedule s
       JOIN chats c ON c.id = s.chat_id
       LEFT JOIN report_sent_state st ON st.chat_id = s.chat_id AND st.period = s.period
       WHERE s.enabled = 1
       ORDER BY s.rowid`,
    )
    .all<ChatRow & { s_period: Period; s_hour: number; s_minute: number; s_last: string | null }>();
  return results.map((r) => ({
    chat: rowToChat(r),
    period: r.s_period,
    hour: r.s_hour,
    minute: r.s_minute,
    lastSent: r.s_last === null ? null : parseIso(r.s_last),
  }));
}

export async function setLastSent(db: D1Database, chatId: number, period: Period, at: number): Promise<void> {
  await db
    .prepare(
      `INSERT INTO report_sent_state (chat_id, period, last_sent_at)
       VALUES (?, ?, ?)
       ON CONFLICT(chat_id, period)
       DO UPDATE SET last_sent_at = excluded.last_sent_at`,
    )
    .bind(chatId, period, toIso(at))
    .run();
}
