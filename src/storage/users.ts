import { toIso } from '../core/clock.ts';

export interface TelegramUser {
  telegramUserId: number;
  username: string | null;
  firstName: string | null;
  lastName: string | null;
}

export function displayName(u: { id: number; username?: string | null; first_name?: string | null; last_name?: string | null }): string {
  if (u.username) return `@${u.username}`;
  const name = [u.first_name, u.last_name].filter((p) => p).join(' ');
  return name || `id:${u.id}`;
}

export async function get(db: D1Database, telegramUserId: number): Promise<TelegramUser | null> {
  const row = await db
    .prepare('SELECT * FROM telegram_users WHERE telegram_user_id = ?')
    .bind(telegramUserId)
    .first<{ telegram_user_id: number; username: string | null; first_name: string | null; last_name: string | null }>();
  if (!row) return null;
  return { telegramUserId: row.telegram_user_id, username: row.username, firstName: row.first_name, lastName: row.last_name };
}

export async function upsert(
  db: D1Database,
  telegramUserId: number,
  username: string | null,
  firstName: string | null,
  lastName: string | null,
  now: number,
): Promise<void> {
  await db
    .prepare(
      `INSERT INTO telegram_users (telegram_user_id, username, first_name, last_name, first_seen_at)
       VALUES (?, ?, ?, ?, ?)
       ON CONFLICT(telegram_user_id) DO UPDATE SET
         username = excluded.username,
         first_name = excluded.first_name,
         last_name = excluded.last_name`,
    )
    .bind(telegramUserId, username, firstName, lastName, toIso(now))
    .run();
}
