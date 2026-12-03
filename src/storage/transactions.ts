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

// Several inserts as one batch (one query against the free plan's 50 per run); returns the new ids.
export async function createMany(db: D1Database, txs: NewTransaction[], now: number): Promise<number[]> {
  const stmt = db.prepare(
    `INSERT INTO transactions
       (chat_id, category_id, amount, kind, occurred_at, source,
        raw_input, ai_confidence, added_by_tg_user_id, created_at,
        is_lump_sum, note)
     VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
     RETURNING id`,
  );
  if (!txs.length) return [];
  const results = await db.batch<{ id: number }>(
    txs.map((t) =>
      stmt.bind(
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
      ),
    ),
  );
  return results.map((r) => r.results[0]!.id);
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

// Search filters (from /find). note_keywords are OR-ed, everything else AND-ed.
export interface TxFilter {
  noteKeywords: string[];
  amountMin: number | null;
  amountMax: number | null;
  dateStart: number | null; // epoch ms
  dateEnd: number | null;
  categoryName: string | null;
  kind: TxKind | null;
}

// SQLite LIKE without ESCAPE: % any run, _ one character, ASCII case folded.
function likeRegex(pattern: string): RegExp {
  let re = '';
  for (const ch of pattern) {
    if (ch === '%') re += '[^]*';
    else if (ch === '_') re += '[^]';
    else if (/[A-Za-z]/.test(ch)) re += `[${ch.toLowerCase()}${ch.toUpperCase()}]`;
    else re += `\\u{${ch.codePointAt(0)!.toString(16)}}`;
  }
  return new RegExp(`^${re}$`, 'u');
}

// The old bot matched notes with a Unicode lower() registered in SQLite; D1 has no
// custom functions, so the note part of the filter runs here.
async function filteredIds(db: D1Database, chatId: number, f: TxFilter): Promise<number[]> {
  let sql = 'SELECT id, note FROM transactions WHERE chat_id = ?';
  const params: (string | number)[] = [chatId];
  if (f.noteKeywords.length) sql += ' AND note IS NOT NULL';
  if (f.amountMin !== null) {
    sql += ' AND amount >= ?';
    params.push(f.amountMin);
  }
  if (f.amountMax !== null) {
    sql += ' AND amount <= ?';
    params.push(f.amountMax);
  }
  if (f.dateStart !== null) {
    sql += ' AND occurred_at >= ?';
    params.push(toIso(f.dateStart));
  }
  if (f.dateEnd !== null) {
    sql += ' AND occurred_at < ?';
    params.push(toIso(f.dateEnd));
  }
  if (f.categoryName) {
    sql += ' AND category_id IN (SELECT id FROM categories WHERE chat_id = ? AND name = ?)';
    params.push(chatId, f.categoryName);
  }
  if (f.kind) {
    sql += ' AND kind = ?';
    params.push(f.kind);
  }
  sql += ' ORDER BY occurred_at DESC, id DESC';
  const { results } = await db.prepare(sql).bind(...params).all<{ id: number; note: string | null }>();
  if (!f.noteKeywords.length) return results.map((r) => r.id);
  const patterns = f.noteKeywords.map((kw) => likeRegex(`%${kw}%`.toLowerCase()));
  return results.filter((r) => patterns.some((p) => p.test(r.note!.toLowerCase()))).map((r) => r.id);
}

export async function countByFilters(db: D1Database, chatId: number, f: TxFilter): Promise<number> {
  return (await filteredIds(db, chatId, f)).length;
}

export async function listByFilters(db: D1Database, chatId: number, f: TxFilter, limit: number, offset = 0): Promise<Transaction[]> {
  const ids = (await filteredIds(db, chatId, f)).slice(offset, offset + limit);
  if (!ids.length) return [];
  const { results } = await db
    .prepare(`SELECT * FROM transactions WHERE id IN (${ids.map(() => '?').join(',')})`)
    .bind(...ids)
    .all<TxRow>();
  const byId = new Map(results.map((r) => [r.id, rowToTx(r)]));
  return ids.map((id) => byId.get(id)!);
}

// "note → category" pairs the chat used most, for the AI prompt.
export async function topNoteCategoryMappings(db: D1Database, chatId: number, limit = 30): Promise<[string, string][]> {
  const { results } = await db
    .prepare(
      `SELECT LOWER(t.note) AS note_key, c.name AS category, COUNT(*) AS cnt
       FROM transactions t
       JOIN categories c ON c.id = t.category_id
       WHERE t.chat_id = ?
         AND t.note IS NOT NULL
         AND TRIM(t.note) != ''
       GROUP BY LOWER(t.note), c.name
       ORDER BY cnt DESC`,
    )
    .bind(chatId)
    .all<{ note_key: string; category: string; cnt: number }>();
  const best = new Map<string, [string, number]>();
  for (const r of results) if (!best.has(r.note_key)) best.set(r.note_key, [r.category, r.cnt]);
  return [...best.entries()]
    .sort((a, b) => b[1][1] - a[1][1])
    .slice(0, limit)
    .map(([note, [cat]]) => [note, cat]);
}

// Most frequent notes (as written) with their category, for the search AI.
export async function distinctNotes(db: D1Database, chatId: number, limit = 40): Promise<[string, string][]> {
  const { results } = await db
    .prepare(
      `SELECT t.note AS note, c.name AS category, COUNT(*) AS cnt
       FROM transactions t
       JOIN categories c ON c.id = t.category_id
       WHERE t.chat_id = ? AND t.note IS NOT NULL AND TRIM(t.note) != ''
       GROUP BY t.note, c.name
       ORDER BY cnt DESC, t.note
       LIMIT ?`,
    )
    .bind(chatId, limit)
    .all<{ note: string; category: string }>();
  return results.map((r) => [r.note, r.category]);
}

export async function listInPeriod(db: D1Database, chatId: number, start: number, end: number): Promise<Transaction[]> {
  const { results } = await db
    .prepare(
      `SELECT * FROM transactions
       WHERE chat_id = ? AND occurred_at >= ? AND occurred_at < ?
       ORDER BY occurred_at`,
    )
    .bind(chatId, toIso(start), toIso(end))
    .all<TxRow>();
  return results.map(rowToTx);
}

// Wallet balance at each of the moments (operations with occurred_at <= it).
// One query for all of them: the original asked once per day.
export async function walletBalancesAt(db: D1Database, chatId: number, moments: number[]): Promise<number[]> {
  if (!moments.length) return [];
  const { results } = await db
    .prepare(
      `WITH m(i, at) AS (VALUES ${moments.map(() => '(?, ?)').join(', ')})
       SELECT (SELECT COALESCE(SUM(
                 CASE kind
                     WHEN 'income' THEN amount
                     WHEN 'withdrawal' THEN amount
                     WHEN 'saving' THEN -amount
                     WHEN 'expense' THEN -amount
                     ELSE 0
                 END), 0)
               FROM transactions
               WHERE chat_id = ? AND occurred_at <= m.at) AS bal
       FROM m ORDER BY m.i`,
    )
    .bind(...moments.flatMap((t, i) => [i, toIso(t)]), chatId)
    .all<{ bal: number }>();
  return results.map((r) => r.bal);
}

// [(category, daily_sum, lump_sum)] sorted by total, descending.
export async function aggregateExpenseSplit(db: D1Database, chatId: number, start: number, end: number): Promise<[string, number, number][]> {
  const { results } = await db
    .prepare(
      `SELECT c.name AS name,
              COALESCE(SUM(CASE WHEN t.is_lump_sum = 0 THEN t.amount ELSE 0 END), 0) AS daily,
              COALESCE(SUM(CASE WHEN t.is_lump_sum = 1 THEN t.amount ELSE 0 END), 0) AS lump
       FROM transactions t
       JOIN categories c ON c.id = t.category_id
       WHERE t.chat_id = ? AND t.kind = 'expense'
         AND t.occurred_at >= ? AND t.occurred_at < ?
       GROUP BY c.name
       ORDER BY (daily + lump) DESC`,
    )
    .bind(chatId, toIso(start), toIso(end))
    .all<{ name: string; daily: number; lump: number }>();
  return results.map((r) => [r.name, r.daily, r.lump]);
}

// Expense notes grouped for the AI advice: [(category, note, is_lump, count, total)].
export async function aggregateNotesForAdvice(
  db: D1Database,
  chatId: number,
  start: number,
  end: number,
): Promise<[string, string, boolean, number, number][]> {
  const { results } = await db
    .prepare(
      `SELECT c.name AS category,
              COALESCE(NULLIF(TRIM(t.note), ''), '(без заметки)') AS note,
              t.is_lump_sum AS is_lump,
              COUNT(*) AS cnt,
              COALESCE(SUM(t.amount), 0) AS total
       FROM transactions t
       JOIN categories c ON c.id = t.category_id
       WHERE t.chat_id = ? AND t.kind = 'expense'
         AND t.occurred_at >= ? AND t.occurred_at < ?
       GROUP BY c.name, LOWER(COALESCE(NULLIF(TRIM(t.note), ''), '(без заметки)')), t.is_lump_sum
       ORDER BY c.name, total DESC`,
    )
    .bind(chatId, toIso(start), toIso(end))
    .all<{ category: string; note: string; is_lump: number; cnt: number; total: number }>();
  return results.map((r) => [r.category, r.note, Boolean(r.is_lump), r.cnt, r.total]);
}
