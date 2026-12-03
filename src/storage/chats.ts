import type { Chat } from '../domain/models.ts';

interface ChatRow {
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
