import { toIso } from '../core/clock.ts';

export async function createPending(db: D1Database, chatId: number, promptMsgId: number, now: number): Promise<void> {
  await db
    .prepare('INSERT OR REPLACE INTO pending_searches (chat_id, prompt_msg_id, created_at) VALUES (?, ?, ?)')
    .bind(chatId, promptMsgId, toIso(now))
    .run();
}
