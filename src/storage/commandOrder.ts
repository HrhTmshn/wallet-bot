export async function getOrder(db: D1Database, chatId: number): Promise<string[]> {
  const { results } = await db
    .prepare('SELECT command FROM command_order WHERE chat_id = ? ORDER BY position')
    .bind(chatId)
    .all<{ command: string }>();
  return results.map((r) => r.command);
}

export async function saveOrder(db: D1Database, chatId: number, names: string[]): Promise<void> {
  const insert = db.prepare('INSERT INTO command_order (chat_id, command, position) VALUES (?, ?, ?)');
  await db.batch([
    db.prepare('DELETE FROM command_order WHERE chat_id = ?').bind(chatId),
    ...names.map((name, i) => insert.bind(chatId, name, i + 1)),
  ]);
}

export async function clear(db: D1Database, chatId: number): Promise<void> {
  await db.prepare('DELETE FROM command_order WHERE chat_id = ?').bind(chatId).run();
}
