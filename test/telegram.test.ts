// Chats recorded from the Python bot (v_0.34.0), replayed through this one.
import { describe, expect, it } from 'vitest';
import transcripts from './fixtures/telegram-transcripts.json';
import { canon, replay } from './replay.ts';

describe('telegram transcripts', () => {
  for (const sc of transcripts as any[]) {
    it(sc.name, async () => {
      const { problems, db, maxQueries } = await replay(sc);
      expect(problems.join('\n\n')).toBe('');
      console.log(`${sc.name}: at most ${maxQueries} queries per update`);
      expect(maxQueries).toBeLessThanOrEqual(40); // free plan: 50 per Worker run
      for (const table of Object.keys(sc.db)) {
        expect(canon(db[table] ?? null), `table ${table}`).toBe(canon(sc.db[table]));
      }
      expect(Object.keys(db).sort()).toEqual(Object.keys(sc.db).sort());
    });
  }
});
