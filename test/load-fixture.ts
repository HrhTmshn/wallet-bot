import { env } from 'cloudflare:test';

export interface Fixture {
  [table: string]: { columns: string[]; rows: unknown[][] };
}

export async function loadFixture(data: Fixture): Promise<void> {
  for (const [table, { columns, rows }] of Object.entries(data)) {
    const stmt = env.DB.prepare(
      `INSERT INTO ${table} (${columns.join(',')}) VALUES (${columns.map(() => '?').join(',')})`,
    );
    if (rows.length) await env.DB.batch(rows.map((r) => stmt.bind(...r)));
  }
}
