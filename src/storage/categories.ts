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
