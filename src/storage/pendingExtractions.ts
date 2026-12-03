// What the AI recognised and the user has not confirmed yet (the preview message).
import { toIso } from '../core/clock.ts';
import type { TxSource } from '../domain/models.ts';

export interface PendingExtraction {
  id: number;
  chatId: number;
  previewMsgId: number | null;
  rawText: string;
  transactions: string;
  source: TxSource;
  confidence: number;
  createdAt: string;
  awaitingNewCatForIdx: number | null;
}

interface Row {
  id: number;
  chat_id: number;
  preview_msg_id: number | null;
  raw_text: string;
  transactions: string;
  source: TxSource;
  confidence: number;
  created_at: string;
  awaiting_new_cat_for_idx: number | null;
}

function fromRow(r: Row): PendingExtraction {
  return {
    id: r.id,
    chatId: r.chat_id,
    previewMsgId: r.preview_msg_id,
    rawText: r.raw_text,
    transactions: r.transactions,
    source: r.source,
    confidence: r.confidence,
    createdAt: r.created_at,
    awaitingNewCatForIdx: r.awaiting_new_cat_for_idx,
  };
}

export async function create(
  db: D1Database,
  chatId: number,
  rawText: string,
  transactions: string,
  source: TxSource,
  confidence: number,
  now: number,
): Promise<PendingExtraction> {
  const res = await db
    .prepare(
      `INSERT INTO pending_extractions
         (chat_id, preview_msg_id, raw_text, transactions, source, confidence, created_at)
       VALUES (?, NULL, ?, ?, ?, ?, ?)`,
    )
    .bind(chatId, rawText, transactions, source, confidence, toIso(now))
    .run();
  return (await getById(db, res.meta.last_row_id))!;
}

export async function getById(db: D1Database, id: number): Promise<PendingExtraction | null> {
  const r = await db.prepare('SELECT * FROM pending_extractions WHERE id = ?').bind(id).first<Row>();
  return r ? fromRow(r) : null;
}

export async function setPreviewMsgId(db: D1Database, id: number, msgId: number): Promise<void> {
  await db.prepare('UPDATE pending_extractions SET preview_msg_id = ? WHERE id = ?').bind(msgId, id).run();
}

export async function updateTransactions(db: D1Database, id: number, transactions: string): Promise<void> {
  await db.prepare('UPDATE pending_extractions SET transactions = ? WHERE id = ?').bind(transactions, id).run();
}

export async function setAwaitingNewCat(db: D1Database, id: number, idx: number | null): Promise<void> {
  await db.prepare('UPDATE pending_extractions SET awaiting_new_cat_for_idx = ? WHERE id = ?').bind(idx, id).run();
}

export async function findByPreviewMsgId(db: D1Database, chatId: number, msgId: number): Promise<PendingExtraction | null> {
  const r = await db
    .prepare('SELECT * FROM pending_extractions WHERE chat_id = ? AND preview_msg_id = ? ORDER BY id DESC LIMIT 1')
    .bind(chatId, msgId)
    .first<Row>();
  return r ? fromRow(r) : null;
}

// true if this call removed it (a second tap on "confirm" finds nothing).
export async function remove(db: D1Database, id: number): Promise<boolean> {
  const res = await db.prepare('DELETE FROM pending_extractions WHERE id = ?').bind(id).run();
  return res.meta.changes > 0;
}
