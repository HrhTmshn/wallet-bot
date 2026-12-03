import { parseIso, toIso } from '../core/clock.ts';
import type { Transaction, TxKind } from '../domain/models.ts';

interface TxRow {
  id: number;
  chat_id: number;
  category_id: number;
  amount: number;
  kind: TxKind;
  occurred_at: string;
  source: Transaction['source'];
  raw_input: string | null;
  ai_confidence: number | null;
  added_by_tg_user_id: number | null;
  created_at: string;
  is_lump_sum: number;
  note: string | null;
}

function rowToTx(r: TxRow): Transaction {
  return {
    id: r.id,
    chatId: r.chat_id,
    categoryId: r.category_id,
    amount: r.amount,
    kind: r.kind,
    occurredAt: parseIso(r.occurred_at),
    source: r.source,
    rawInput: r.raw_input,
    aiConfidence: r.ai_confidence,
    addedByTgUserId: r.added_by_tg_user_id,
    createdAt: r.created_at,
    isLumpSum: Boolean(r.is_lump_sum),
    note: r.note,
  };
}

export type KindTotals = Partial<Record<TxKind, number>>;

export async function getById(db: D1Database, id: number): Promise<Transaction | null> {
  const row = await db.prepare('SELECT * FROM transactions WHERE id = ?').bind(id).first<TxRow>();
  return row ? rowToTx(row) : null;
}

export async function listRecent(db: D1Database, chatId: number, limit: number, offset = 0): Promise<Transaction[]> {
  const { results } = await db
    .prepare(
      `SELECT * FROM transactions
       WHERE chat_id = ?
       ORDER BY occurred_at DESC, id DESC
       LIMIT ? OFFSET ?`,
    )
    .bind(chatId, limit, offset)
    .all<TxRow>();
  return results.map(rowToTx);
}

export async function countForChat(db: D1Database, chatId: number): Promise<number> {
  const row = await db
    .prepare('SELECT COUNT(*) AS n FROM transactions WHERE chat_id = ?')
    .bind(chatId)
    .first<{ n: number }>();
  return row?.n ?? 0;
}

function totalsByKind(rows: { kind: TxKind; total: number }[]): KindTotals {
  const out: KindTotals = {};
  for (const r of rows) out[r.kind] = r.total;
  return out;
}

export async function sumByKind(db: D1Database, chatId: number, start: number, end: number): Promise<KindTotals> {
  const { results } = await db
    .prepare(
      `SELECT kind, COALESCE(SUM(amount), 0) AS total
       FROM transactions
       WHERE chat_id = ? AND occurred_at >= ? AND occurred_at < ?
       GROUP BY kind`,
    )
    .bind(chatId, toIso(start), toIso(end))
    .all<{ kind: TxKind; total: number }>();
  return totalsByKind(results);
}

export async function sumByKindAll(db: D1Database, chatId: number): Promise<KindTotals> {
  const { results } = await db
    .prepare(
      `SELECT kind, COALESCE(SUM(amount), 0) AS total
       FROM transactions
       WHERE chat_id = ?
       GROUP BY kind`,
    )
    .bind(chatId)
    .all<{ kind: TxKind; total: number }>();
  return totalsByKind(results);
}

async function sumExpense(db: D1Database, chatId: number, start: number, end: number, lump: 0 | 1): Promise<number> {
  const row = await db
    .prepare(
      `SELECT COALESCE(SUM(amount), 0) AS total
       FROM transactions
       WHERE chat_id = ? AND occurred_at >= ? AND occurred_at < ?
         AND kind = 'expense' AND is_lump_sum = ?`,
    )
    .bind(chatId, toIso(start), toIso(end), lump)
    .first<{ total: number }>();
  return row?.total ?? 0;
}

export function sumLumpInPeriod(db: D1Database, chatId: number, start: number, end: number): Promise<number> {
  return sumExpense(db, chatId, start, end, 1);
}

export function sumTodayNonLump(db: D1Database, chatId: number, start: number, end: number): Promise<number> {
  return sumExpense(db, chatId, start, end, 0);
}

export interface CategoryTotal {
  name: string;
  kind: TxKind;
  total: number;
}

export async function aggregateByCategory(
  db: D1Database,
  chatId: number,
  start: number,
  end: number,
  kind?: TxKind,
): Promise<CategoryTotal[]> {
  let sql =
    'SELECT c.name AS name, t.kind AS kind, COALESCE(SUM(t.amount), 0) AS total ' +
    'FROM transactions t ' +
    'JOIN categories c ON c.id = t.category_id ' +
    'WHERE t.chat_id = ? AND t.occurred_at >= ? AND t.occurred_at < ?';
  const params: (string | number)[] = [chatId, toIso(start), toIso(end)];
  if (kind !== undefined) {
    sql += ' AND t.kind = ?';
    params.push(kind);
  }
  sql += ' GROUP BY c.name, t.kind ORDER BY total DESC';
  const { results } = await db.prepare(sql).bind(...params).all<CategoryTotal>();
  return results;
}

export interface NewTransaction {
  chatId: number;
  categoryId: number;
  amount: number;
  kind: TxKind;
  source: Transaction['source'];
  occurredAt?: number;
  rawInput?: string | null;
  aiConfidence?: number | null;
  addedByTgUserId?: number | null;
  isLumpSum?: boolean;
  note?: string | null;
}

export async function create(db: D1Database, t: NewTransaction, now: number): Promise<Transaction> {
  const res = await db
    .prepare(
      `INSERT INTO transactions
         (chat_id, category_id, amount, kind, occurred_at, source,
          raw_input, ai_confidence, added_by_tg_user_id, created_at,
          is_lump_sum, note)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
    )
    .bind(
      t.chatId,
      t.categoryId,
      t.amount,
      t.kind,
      toIso(t.occurredAt ?? now),
      t.source,
      t.rawInput ?? null,
      t.aiConfidence ?? null,
      t.addedByTgUserId ?? null,
      toIso(now),
      t.isLumpSum ? 1 : 0,
      t.note ?? null,
    )
    .run();
  return (await getById(db, res.meta.last_row_id))!;
}

async function change(db: D1Database, sql: string, ...params: unknown[]): Promise<boolean> {
  const res = await db.prepare(sql).bind(...params).run();
  return res.meta.changes > 0;
}

export const updateAmount = (db: D1Database, id: number, chatId: number, amount: number) =>
  change(db, 'UPDATE transactions SET amount = ? WHERE id = ? AND chat_id = ?', amount, id, chatId);
export const updateNote = (db: D1Database, id: number, chatId: number, note: string | null) =>
  change(db, 'UPDATE transactions SET note = ? WHERE id = ? AND chat_id = ?', note, id, chatId);
export const updateOccurredAt = (db: D1Database, id: number, chatId: number, at: number) =>
  change(db, 'UPDATE transactions SET occurred_at = ? WHERE id = ? AND chat_id = ?', toIso(at), id, chatId);
export const updateCategory = (db: D1Database, id: number, chatId: number, categoryId: number) =>
  change(db, 'UPDATE transactions SET category_id = ? WHERE id = ? AND chat_id = ?', categoryId, id, chatId);
export const updateIsLumpSum = (db: D1Database, id: number, chatId: number, lump: boolean) =>
  change(db, 'UPDATE transactions SET is_lump_sum = ? WHERE id = ? AND chat_id = ?', lump ? 1 : 0, id, chatId);
export const remove = (db: D1Database, id: number, chatId: number) =>
  change(db, 'DELETE FROM transactions WHERE id = ? AND chat_id = ?', id, chatId);

export function updateKind(db: D1Database, id: number, chatId: number, kind: TxKind, resetLump: boolean): Promise<boolean> {
  return resetLump
    ? change(db, 'UPDATE transactions SET kind = ?, is_lump_sum = 0 WHERE id = ? AND chat_id = ?', kind, id, chatId)
    : change(db, 'UPDATE transactions SET kind = ? WHERE id = ? AND chat_id = ?', kind, id, chatId);
}
