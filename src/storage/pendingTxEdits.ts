import { toIso } from '../core/clock.ts';

export type EditField = 'amount' | 'note' | 'date' | 'new_category';

export interface PendingTxEdit {
  chatId: number;
  promptMsgId: number;
  transactionId: number;
  field: EditField;
  cardMsgId: number;
  listPage: number;
  listSid: string | null;
}

interface Row {
  chat_id: number;
  prompt_msg_id: number;
  transaction_id: number;
  field: EditField;
  card_msg_id: number;
  list_page: number;
  list_sid: string | null;
}

export async function create(db: D1Database, e: PendingTxEdit, now: number): Promise<void> {
  await db
    .prepare(
      `INSERT OR REPLACE INTO pending_tx_edits
         (chat_id, prompt_msg_id, transaction_id, field, card_msg_id, list_page, created_at, list_sid)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?)`,
    )
    .bind(e.chatId, e.promptMsgId, e.transactionId, e.field, e.cardMsgId, e.listPage, toIso(now), e.listSid)
    .run();
}

export async function getByPromptMsg(db: D1Database, chatId: number, promptMsgId: number): Promise<PendingTxEdit | null> {
  const r = await db
    .prepare('SELECT * FROM pending_tx_edits WHERE chat_id = ? AND prompt_msg_id = ?')
    .bind(chatId, promptMsgId)
    .first<Row>();
  if (!r) return null;
  return {
    chatId: r.chat_id,
    promptMsgId: r.prompt_msg_id,
    transactionId: r.transaction_id,
    field: r.field,
    cardMsgId: r.card_msg_id,
    listPage: r.list_page,
    listSid: r.list_sid,
  };
}

export async function remove(db: D1Database, chatId: number, promptMsgId: number): Promise<void> {
  await db
    .prepare('DELETE FROM pending_tx_edits WHERE chat_id = ? AND prompt_msg_id = ?')
    .bind(chatId, promptMsgId)
    .run();
}
