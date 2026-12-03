// ChartSpec -> PNG, behind a guard against the Worker being killed mid-drawing.
import { type ChartSpec, svgFor } from './charts.ts';

export type ChartRenderer = (specs: ChartSpec[]) => Promise<Uint8Array[]>;
export type DrawPng = (svg: string) => Promise<Uint8Array>;

export class ChartsOff extends Error {}

const STALE_MS = 120_000; // a drawing takes well under a second
const TEXT_FOR_MS = 86_400_000;

export function guardedRenderer(db: D1Database, now: () => number, draw: DrawPng): ChartRenderer {
  return async (specs) => {
    const t = now();
    const row = await db
      .prepare('SELECT started_at, text_until FROM chart_guard WHERE id = 1')
      .first<{ started_at: number | null; text_until: number | null }>();
    if (row?.text_until && row.text_until > t) throw new ChartsOff('charts are off for now');
    if (row?.started_at && t - row.started_at > STALE_MS) {
      await db.prepare('UPDATE chart_guard SET started_at = NULL, text_until = ? WHERE id = 1').bind(t + TEXT_FOR_MS).run();
      console.error('chart drawing was cut off last time; text reports for a day');
      throw new ChartsOff('chart drawing was cut off');
    }
    await db
      .prepare('INSERT INTO chart_guard (id, started_at) VALUES (1, ?) ON CONFLICT(id) DO UPDATE SET started_at = excluded.started_at')
      .bind(t)
      .run();
    try {
      const pngs: Uint8Array[] = [];
      for (const spec of specs) pngs.push(await draw(svgFor(spec)));
      return pngs;
    } finally {
      await db.prepare('UPDATE chart_guard SET started_at = NULL WHERE id = 1').run();
    }
  };
}
