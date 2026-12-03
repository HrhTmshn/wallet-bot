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
