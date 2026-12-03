import { toIso } from '../core/clock.ts';
import type { Chat } from '../domain/models.ts';

export interface ChatRow {
  id: number;
  telegram_chat_id: number;
  kind: Chat['kind'];
  title: string | null;
  status: Chat['status'];
  currency: string;
  timezone: string;
  created_at: string;
  approved_at: string | null;
  pay_day: number | null;
  max_daily_plan: number | null;
  hide_amounts: number;
  silent: number;
  hide_savings: number;
  chart_theme: string;
}

export function rowToChat(r: ChatRow): Chat {
  return {
    id: r.id,
    telegramChatId: r.telegram_chat_id,
    kind: r.kind,
    title: r.title,
    status: r.status,
    currency: r.currency,
    timezone: r.timezone,
    createdAt: r.created_at,
    approvedAt: r.approved_at,
    payDay: r.pay_day,
    maxDailyPlan: r.max_daily_plan,
    hideAmounts: Boolean(r.hide_amounts),
    silent: Boolean(r.silent),
    hideSavings: Boolean(r.hide_savings),
    chartTheme: r.chart_theme,
  };
}

export async function getById(db: D1Database, id: number): Promise<Chat | null> {
  const row = await db.prepare('SELECT * FROM chats WHERE id = ?').bind(id).first<ChatRow>();
  return row ? rowToChat(row) : null;
}

export async function getByTgId(db: D1Database, telegramChatId: number): Promise<Chat | null> {
  const row = await db
    .prepare('SELECT * FROM chats WHERE telegram_chat_id = ?')
    .bind(telegramChatId)
    .first<ChatRow>();
  return row ? rowToChat(row) : null;
}

export async function createPending(
  db: D1Database,
  telegramChatId: number,
  kind: Chat['kind'],
  title: string | null,
  now: number,
): Promise<Chat> {
  await db
    .prepare(`INSERT INTO chats (telegram_chat_id, kind, title, status, created_at) VALUES (?, ?, ?, 'pending', ?)`)
    .bind(telegramChatId, kind, title, toIso(now))
    .run();
  return (await getByTgId(db, telegramChatId))!;
}

export async function ensureAdminChat(db: D1Database, telegramChatId: number, title: string | null, now: number): Promise<Chat> {
  const existing = await getByTgId(db, telegramChatId);
  const ts = toIso(now);
  if (existing === null) {
    await db
      .prepare(
        `INSERT INTO chats (telegram_chat_id, kind, title, status, created_at, approved_at)
         VALUES (?, 'private', ?, 'active', ?, ?)`,
      )
      .bind(telegramChatId, title, ts, ts)
      .run();
  } else if (existing.status !== 'active') {
    await db
      .prepare(`UPDATE chats SET status = 'active', approved_at = ? WHERE telegram_chat_id = ?`)
      .bind(ts, telegramChatId)
      .run();
  }
  return (await getByTgId(db, telegramChatId))!;
}

export async function setStatus(
  db: D1Database,
  telegramChatId: number,
  status: Chat['status'],
  now: number,
): Promise<Chat | null> {
  const approved = status === 'active' ? toIso(now) : null;
  await db
    .prepare('UPDATE chats SET status = ?, approved_at = COALESCE(?, approved_at) WHERE telegram_chat_id = ?')
    .bind(status, approved, telegramChatId)
    .run();
  return getByTgId(db, telegramChatId);
}

export async function updateTitle(db: D1Database, telegramChatId: number, title: string | null): Promise<void> {
  if (title === null) return;
  await db
    .prepare('UPDATE chats SET title = ? WHERE telegram_chat_id = ? AND (title IS NULL OR title != ?)')
    .bind(title, telegramChatId, title)
    .run();
}

export async function listAll(db: D1Database): Promise<Chat[]> {
  const { results } = await db.prepare('SELECT * FROM chats ORDER BY created_at DESC').all<ChatRow>();
  return results.map(rowToChat);
}

export async function listByStatus(db: D1Database, status: Chat['status']): Promise<Chat[]> {
  const { results } = await db
    .prepare('SELECT * FROM chats WHERE status = ? ORDER BY created_at DESC')
    .bind(status)
    .all<ChatRow>();
  return results.map(rowToChat);
}

type Column = 'pay_day' | 'max_daily_plan' | 'hide_amounts' | 'silent' | 'hide_savings' | 'chart_theme';

async function setColumn(db: D1Database, chatId: number, column: Column, value: unknown): Promise<Chat | null> {
  await db.prepare(`UPDATE chats SET ${column} = ? WHERE id = ?`).bind(value, chatId).run();
  return getById(db, chatId);
}

export const setPayDay = (db: D1Database, chatId: number, v: number | null) => setColumn(db, chatId, 'pay_day', v);
export const setMaxDailyPlan = (db: D1Database, chatId: number, v: number | null) =>
  setColumn(db, chatId, 'max_daily_plan', v);
export const setHideAmounts = (db: D1Database, chatId: number, v: boolean) =>
  setColumn(db, chatId, 'hide_amounts', v ? 1 : 0);
export const setSilent = (db: D1Database, chatId: number, v: boolean) => setColumn(db, chatId, 'silent', v ? 1 : 0);
export const setHideSavings = (db: D1Database, chatId: number, v: boolean) =>
  setColumn(db, chatId, 'hide_savings', v ? 1 : 0);
export const setChartTheme = (db: D1Database, chatId: number, v: string) => setColumn(db, chatId, 'chart_theme', v);

export async function deleteByTgId(db: D1Database, telegramChatId: number): Promise<boolean> {
  const res = await db.prepare('DELETE FROM chats WHERE telegram_chat_id = ?').bind(telegramChatId).run();
  return res.meta.changes > 0;
}
