import { toIso } from '../core/clock.ts';
import type { Category } from '../domain/models.ts';

interface CategoryRow {
  id: number;
  chat_id: number;
  name: string;
  kind: Category['kind'];
  is_archived: number;
  created_at: string;
}

function rowToCategory(r: CategoryRow): Category {
  return {
    id: r.id,
    chatId: r.chat_id,
    name: r.name,
    kind: r.kind,
    isArchived: Boolean(r.is_archived),
    createdAt: r.created_at,
  };
}

export async function getById(db: D1Database, id: number): Promise<Category | null> {
  const row = await db.prepare('SELECT * FROM categories WHERE id = ?').bind(id).first<CategoryRow>();
  return row ? rowToCategory(row) : null;
}

export async function namesById(db: D1Database, ids: Iterable<number>): Promise<Map<number, string>> {
  const unique = [...new Set(ids)];
  if (unique.length === 0) return new Map();
  const placeholders = unique.map(() => '?').join(',');
  const { results } = await db
    .prepare(`SELECT id, name FROM categories WHERE id IN (${placeholders})`)
    .bind(...unique)
    .all<{ id: number; name: string }>();
  return new Map(results.map((r) => [r.id, r.name]));
}

export async function create(db: D1Database, chatId: number, name: string, kind: Category['kind'], now: number): Promise<Category> {
  const res = await db
    .prepare('INSERT INTO categories (chat_id, name, kind, created_at) VALUES (?, ?, ?, ?)')
    .bind(chatId, name, kind, toIso(now))
    .run();
  return (await getById(db, res.meta.last_row_id))!;
}

export async function getByName(db: D1Database, chatId: number, name: string): Promise<Category | null> {
  const row = await db
    .prepare('SELECT * FROM categories WHERE chat_id = ? AND name = ?')
    .bind(chatId, name)
    .first<CategoryRow>();
  return row ? rowToCategory(row) : null;
}

// All of the chat's categories, archived ones too, by name.
export async function byNameForChat(db: D1Database, chatId: number): Promise<Map<string, Category>> {
  const { results } = await db.prepare('SELECT * FROM categories WHERE chat_id = ?').bind(chatId).all<CategoryRow>();
  return new Map(results.map((r) => [r.name, rowToCategory(r)]));
}

export async function listForChat(db: D1Database, chatId: number, kind?: Category['kind']): Promise<Category[]> {
  let sql = 'SELECT * FROM categories WHERE chat_id = ?';
  const params: (string | number)[] = [chatId];
  if (kind !== undefined) {
    sql += ' AND kind = ?';
    params.push(kind);
  }
  sql += ' AND is_archived = 0 ORDER BY name';
  const { results } = await db.prepare(sql).bind(...params).all<CategoryRow>();
  return results.map(rowToCategory);
}

export async function listWithCounts(db: D1Database, chatId: number): Promise<[Category, number][]> {
  const { results } = await db
    .prepare(
      `SELECT c.*, COUNT(t.id) AS tx_count
       FROM categories c
       LEFT JOIN transactions t ON t.category_id = c.id
       WHERE c.chat_id = ? AND c.is_archived = 0
       GROUP BY c.id
       ORDER BY c.kind, c.name`,
    )
    .bind(chatId)
    .all<CategoryRow & { tx_count: number }>();
  return results.map((r) => [rowToCategory(r), r.tx_count]);
}

export async function remove(db: D1Database, id: number): Promise<void> {
  await db.prepare('DELETE FROM categories WHERE id = ?').bind(id).run();
}

export async function setArchived(db: D1Database, id: number, archived: boolean): Promise<void> {
  await db.prepare('UPDATE categories SET is_archived = ? WHERE id = ?').bind(archived ? 1 : 0, id).run();
}

export async function rename(db: D1Database, id: number, name: string): Promise<void> {
  await db.prepare('UPDATE categories SET name = ? WHERE id = ?').bind(name, id).run();
}

const DEFAULT_CATEGORIES: [string, Category['kind']][] = [
  ['Зарплата', 'income'],
  ['Подработка', 'income'],
  ['Подарки', 'income'],
  ['Еда', 'expense'],
  ['Транспорт', 'expense'],
  ['Аренда', 'expense'],
  ['ЖКХ', 'expense'],
  ['Здоровье', 'expense'],
  ['Одежда', 'expense'],
  ['Развлечения', 'expense'],
  ['Связь', 'expense'],
  ['Семейный котёл', 'expense'],
  ['Прочее', 'expense'],
  ['Накопления', 'saving'],
  ['Возврат из накоплений', 'withdrawal'],
];

export const WITHDRAWAL_CATEGORY_NAME = 'Возврат из накоплений';

export async function ensureWithdrawalCategory(db: D1Database, chatId: number, now: number): Promise<Category> {
  return (await getByName(db, chatId, WITHDRAWAL_CATEGORY_NAME)) ?? create(db, chatId, WITHDRAWAL_CATEGORY_NAME, 'withdrawal', now);
}

// Adds the default categories a chat doesn't have yet; one round trip.
export async function seedForChat(db: D1Database, chatId: number, now: number): Promise<number> {
  const insert = db.prepare('INSERT OR IGNORE INTO categories (chat_id, name, kind, created_at) VALUES (?, ?, ?, ?)');
  const results = await db.batch(DEFAULT_CATEGORIES.map(([name, kind]) => insert.bind(chatId, name, kind, toIso(now))));
  return results.reduce((n, r) => n + r.meta.changes, 0);
}

// Active categories with at least one transaction (for the search AI).
export async function listNonempty(db: D1Database, chatId: number): Promise<Category[]> {
  const { results } = await db
    .prepare(
      `SELECT c.* FROM categories c
       WHERE c.chat_id = ? AND c.is_archived = 0
         AND EXISTS (SELECT 1 FROM transactions t WHERE t.category_id = c.id)
       ORDER BY c.name`,
    )
    .bind(chatId)
    .all<CategoryRow>();
  return results.map(rowToCategory);
}
