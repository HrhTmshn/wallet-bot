// Replays chats recorded from the Python bot (v_0.34.0) through this one and compares
// every Bot API call and the DB at the end of each scenario.
import { env } from 'cloudflare:test';
import { describe, expect, it } from 'vitest';
import dataset from './fixtures/sample-data.json';
import transcripts from './fixtures/telegram-transcripts.json';
import { Api, type Params, TelegramError, type Transport } from '../src/telegram/api.ts';
import { handleUpdate } from '../src/telegram/bot.ts';
import * as chats from '../src/storage/chats.ts';

const BOT_USER = { id: 123456, is_bot: true, first_name: 'Wallet', username: 'wallet_test_bot' };
const ADMIN_ID = 1000;
const SKIP_TABLES = new Set(['fsm_state', 'd1_migrations', '_cf_KV', '_cf_METADATA']);

function canon(v: unknown): string {
  return JSON.stringify(v, (_k, val) =>
    val && typeof val === 'object' && !Array.isArray(val)
      ? Object.fromEntries(Object.entries(val).sort(([a], [b]) => (a < b ? -1 : 1)))
      : val,
  );
}

interface Call {
  method: string;
  params: Params;
  _result?: number;
  _error?: string;
}

class FakeTelegram implements Transport {
  calls: Call[] = [];
  expected: Call[] = [];
  messages = new Map<string, { raw: string; markup: string }>();

  async call(method: string, params: Params): Promise<unknown> {
    const i = this.calls.length;
    const call: Call = { method, params: JSON.parse(JSON.stringify(params)) };
    this.calls.push(call);
    const want = this.expected[i];
    if (method === 'getMe') return BOT_USER;
    if (method === 'sendMessage') {
      const id = want?._result ?? 90000 + i;
      call._result = id;
      this.messages.set(`${params.chat_id}:${id}`, { raw: String(params.text), markup: canon(params.reply_markup ?? null) });
      return { message_id: id, date: 0, chat: { id: params.chat_id, type: 'private' }, text: params.text };
    }
    if (method === 'editMessageText') {
      const key = `${params.chat_id}:${params.message_id}`;
      const stored = this.messages.get(key);
      if (!stored) {
        call._error = 'not found';
        throw new TelegramError(method, 400, 'Bad Request: message to edit not found');
      }
      const markup = canon(params.reply_markup ?? null);
      if (stored.raw === params.text && stored.markup === markup) {
        call._error = 'not modified';
        throw new TelegramError(method, 400, 'Bad Request: message is not modified');
      }
      this.messages.set(key, { raw: String(params.text), markup });
      return { message_id: params.message_id, date: 0, chat: { id: params.chat_id, type: 'private' }, text: params.text };
    }
    if (['answerCallbackQuery', 'setMyCommands', 'deleteMyCommands'].includes(method)) return true;
    throw new Error(`unexpected method ${method}`);
  }
}

async function resetDb(): Promise<void> {
  const { results } = await env.DB.prepare(
    "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE '_cf_%' AND name != 'd1_migrations'",
  ).all<{ name: string }>();
  await env.DB.prepare('PRAGMA foreign_keys = OFF').run();
  await env.DB.batch(results.map((r) => env.DB.prepare(`DELETE FROM ${r.name}`)));
  await env.DB.prepare('PRAGMA foreign_keys = ON').run();
  const d = dataset as Record<string, { columns: string[]; rows: unknown[][] }>;
  for (const [table, { columns, rows }] of Object.entries(d)) {
    const stmt = env.DB.prepare(`INSERT INTO ${table} (${columns.join(',')}) VALUES (${columns.map(() => '?').join(',')})`);
    if (rows.length) await env.DB.batch(rows.map((r) => stmt.bind(...r)));
  }
}

async function dumpDb(): Promise<Record<string, unknown[][]>> {
  const { results } = await env.DB.prepare(
    "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name",
  ).all<{ name: string }>();
  const out: Record<string, unknown[][]> = {};
  for (const { name } of results) {
    if (SKIP_TABLES.has(name)) continue;
    const sql = name === 'sqlite_sequence' ? 'SELECT * FROM sqlite_sequence ORDER BY name' : `SELECT * FROM ${name} ORDER BY rowid`;
    const rows = await env.DB.prepare(sql).raw();
    out[name] = rows;
  }
  return out;
}

const strip = (calls: Call[]) => calls.map((c) => canon({ method: c.method, params: c.params }));

describe('telegram transcripts', () => {
  for (const sc of transcripts as any[]) {
    it(sc.name, async () => {
      await resetDb();
      const tg = new FakeTelegram();
      const api = new Api(tg, async (id) => {
        const chat = await chats.getByTgId(env.DB, id);
        return Boolean(chat && chat.status === 'active' && chat.silent);
      });
      const problems: string[] = [];
      for (const [n, step] of (sc.steps as any[]).entries()) {
        tg.calls = [];
        tg.expected = step.calls;
        let error: string | null = null;
        try {
          await handleUpdate({ db: env.DB, api, adminId: ADMIN_ID, now: Date.parse(step.now), onFreeText: async () => {} }, step.update);
        } catch (e) {
          error = String(e);
        }
        const got = strip(tg.calls);
        const want = strip(step.calls);
        if (canon(got) !== canon(want) || Boolean(error) !== Boolean(step.error)) {
          const what = step.update.message?.text ?? step.update.callback_query?.data;
          problems.push(
            `step ${n} ${JSON.stringify(what)} error=${error} (py ${step.error})\n` +
              want.map((w, i) => (w === got[i] ? `  = ${w.slice(0, 160)}` : `  - ${w}\n  + ${got[i]}`)).join('\n') +
              (got.length > want.length ? '\n' + got.slice(want.length).map((g) => `  + ${g}`).join('\n') : ''),
          );
          if (problems.length >= 3) break;
        }
      }
      expect(problems.join('\n\n')).toBe('');
      const db = await dumpDb();
      for (const table of Object.keys(sc.db)) {
        expect(canon(db[table] ?? null), `table ${table}`).toBe(canon(sc.db[table]));
      }
      expect(Object.keys(db).sort()).toEqual(Object.keys(sc.db).sort());
    });
  }
});
