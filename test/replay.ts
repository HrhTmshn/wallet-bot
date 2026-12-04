// Replays a chat recorded from the Python bot (v_0.34.0) through this one: a fake
// Telegram answers the Bot API, scripted AI answers stand in for the models, and
// every Bot API call, every AI call and the DB at the end must match.
import { env } from 'cloudflare:test';
import dataset from './fixtures/sample-data.json';
import { AIProviderDown, AIProviderError, AIRateLimited, type Budget } from '../src/ai/errors.ts';
import { type AiTransports, DownAlerts, makeAi } from '../src/ai/index.ts';
import { ADVICE_SYSTEM_PROMPT, RECEIPT_SYSTEM_PROMPT, SEARCH_SYSTEM_PROMPT, SYSTEM_PROMPT } from '../src/ai/prompts.ts';
import { Api, InputFile, type Params, TelegramError, type Transport } from '../src/telegram/api.ts';
import { fixed2 } from '../src/core/num.ts';
import type { ChartSpec } from '../src/reports/charts.ts';
import type { ChartRenderer } from '../src/reports/render.ts';
import { runTick } from '../src/reports/scheduler.ts';
import { handleUpdate } from '../src/telegram/bot.ts';
import * as chats from '../src/storage/chats.ts';

const BOT_USER = { id: 123456, is_bot: true, first_name: 'Wallet', username: 'wallet_test_bot' };
const ADMIN_ID = 1000;
const SKIP_TABLES = new Set(['fsm_state', 'ai_down_alerts', 'chart_guard', 'd1_migrations', '_cf_KV', '_cf_METADATA']);

export function canon(v: unknown): string {
  return JSON.stringify(v, (_k, val) =>
    val && typeof val === 'object' && !Array.isArray(val)
      ? Object.fromEntries(Object.entries(val).sort(([a], [b]) => (a < b ? -1 : 1)))
      : val,
  );
}

// Charts are compared as what is drawn (numbers as Python's :.2f), not as PNGs.
function specJson(spec: ChartSpec): unknown {
  if (spec.chart === 'breakdown') return { ...spec, rows: spec.rows.map(([n, d, l]) => [n, fixed2(d), fixed2(l)]) };
  return { ...spec, plan: spec.plan.map(fixed2), actual: spec.actual.map(fixed2) };
}

export const fakeCharts: ChartRenderer = async (specs) =>
  specs.map((spec) => new TextEncoder().encode(JSON.stringify(specJson(spec))));

function plain(v: unknown): unknown {
  if (v instanceof InputFile) return JSON.parse(new TextDecoder().decode(v.data));
  if (Array.isArray(v)) return v.map(plain);
  if (v && typeof v === 'object') return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, plain(x)]));
  return v;
}

interface Call {
  method: string;
  params: Params;
  _result?: number | number[];
  _error?: string;
}

class FakeTelegram implements Transport {
  calls: Call[] = [];
  expected: Call[] = [];
  messages = new Map<string, { raw: string; markup: string }>();

  async call(method: string, params: Params): Promise<unknown> {
    const i = this.calls.length;
    const call: Call = { method, params: JSON.parse(JSON.stringify(plain(params))) };
    this.calls.push(call);
    const want = this.expected[i];
    if (method === 'getMe') return BOT_USER;
    if (method === 'getFile') return { file_id: params.file_id, file_unique_id: 'u', file_path: `files/${params.file_id}` };
    if (method === 'sendMessage') {
      const id = (want?._result as number | undefined) ?? 90000 + i;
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
    if (method === 'sendPhoto') {
      call._result = (want?._result as number | undefined) ?? 90000 + i;
      return { message_id: call._result, date: 0, chat: { id: params.chat_id, type: 'private' }, photo: [] };
    }
    if (method === 'sendMediaGroup') {
      const ids = (want?._result as number[] | undefined) ?? (params.media as unknown[]).map((_, k) => 90000 + i * 10 + k);
      call._result = ids;
      return ids.map((id) => ({ message_id: id, date: 0, chat: { id: params.chat_id, type: 'private' }, photo: [] }));
    }
    if (['answerCallbackQuery', 'setMyCommands', 'deleteMyCommands'].includes(method)) return true;
    throw new Error(`unexpected method ${method}`);
  }

  async download(filePath: string): Promise<Uint8Array> {
    if (filePath.startsWith('files/fail')) throw new Error('download failed');
    return new TextEncoder().encode(`bytes:${filePath}`);
  }
}

const PROMPT_NAMES = new Map([
  [SYSTEM_PROMPT, 'SYSTEM_PROMPT'],
  [SEARCH_SYSTEM_PROMPT, 'SEARCH_SYSTEM_PROMPT'],
  [RECEIPT_SYSTEM_PROMPT, 'RECEIPT_SYSTEM_PROMPT'],
  [ADVICE_SYSTEM_PROMPT, 'ADVICE_SYSTEM_PROMPT'],
]);

// The retry hint quotes the validation errors, worded differently from pydantic.
function hintFree(text: string): string {
  const i = text.indexOf('Ошибка: ');
  return i < 0 ? text : text.slice(0, i + 'Ошибка: '.length) + '<errors>';
}

const ERRORS = { rate: AIRateLimited, down: AIProviderDown, provider: AIProviderError };
type Item = string | null | { error: keyof typeof ERRORS; msg?: string };

// Scripted model answers, the same ones the recorded Python runs got.
class ScriptedAi {
  queues: Record<string, Item[]> = {};
  log: unknown[] = [];

  load(script: Record<string, Item[]> | null | undefined): void {
    this.queues = Object.fromEntries(Object.entries(script ?? {}).map(([k, v]) => [k, [...v]]));
    this.log = [];
  }

  next(service: string): string | null {
    const q = this.queues[service];
    if (!q?.length) throw new Error(`no scripted ${service} answer`);
    const item = q.shift()!;
    if (item && typeof item === 'object') throw new ERRORS[item.error](item.msg ?? item.error);
    return item;
  }

  transports(): AiTransports {
    return {
      groqChat: async (req) => {
        this.log.push({
          service: 'groq',
          temperature: req.temperature,
          messages: req.messages.map((m) => ({ role: m.role, content: PROMPT_NAMES.get(m.content) ?? hintFree(m.content) })),
        });
        return this.next('groq');
      },
      geminiGenerate: async (req) => {
        this.log.push({
          service: 'gemini',
          system: PROMPT_NAMES.get(req.system) ?? req.system,
          temperature: req.temperature,
          schema: req.schema ?? null,
          parts: req.parts,
        });
        return this.next('gemini');
      },
      groqTranscribe: async (audio, mime, lang) => {
        this.log.push({ service: 'whisper', audio: new TextDecoder().decode(audio), mime, lang });
        return this.next('whisper') ?? '';
      },
    };
  }

  budget(): Budget {
    return {
      remainingMs: () => Infinity,
      sleep: async (ms) => void this.log.push({ sleep: ms / 1000 }),
    };
  }
}

// Counts the queries one update makes: a Worker run on the free plan may make
// at most 50 (a batch counts as one).
export function countingDb(db: D1Database, counter: { n: number }): D1Database {
  const real = new WeakMap<object, D1PreparedStatement>();
  const wrap = (stmt: D1PreparedStatement): D1PreparedStatement => {
    const proxy = new Proxy(stmt, {
      get(t, key) {
        if (key === 'bind') return (...args: unknown[]) => wrap(t.bind(...args));
        const v = Reflect.get(t, key);
        if (typeof v !== 'function') return v;
        if (['first', 'all', 'run', 'raw'].includes(String(key))) {
          return (...args: unknown[]) => {
            counter.n++;
            return v.apply(t, args);
          };
        }
        return v.bind(t);
      },
    });
    real.set(proxy, stmt);
    return proxy;
  };
  return new Proxy(db, {
    get(t, key) {
      if (key === 'prepare') return (sql: string) => wrap(t.prepare(sql));
      if (key === 'batch') {
        return (stmts: D1PreparedStatement[]) => {
          counter.n++;
          return t.batch(stmts.map((x) => real.get(x) ?? x));
        };
      }
      const v = Reflect.get(t, key);
      return typeof v === 'function' ? v.bind(t) : v;
    },
  });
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

export async function dumpDb(): Promise<Record<string, unknown[][]>> {
  const { results } = await env.DB.prepare("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name").all<{ name: string }>();
  const out: Record<string, unknown[][]> = {};
  for (const { name } of results) {
    if (SKIP_TABLES.has(name)) continue;
    const sql = name === 'sqlite_sequence' ? 'SELECT * FROM sqlite_sequence ORDER BY name' : `SELECT * FROM ${name} ORDER BY rowid`;
    out[name] = await env.DB.prepare(sql).raw();
  }
  return out;
}

const callStrings = (calls: Call[]) => calls.map((c) => canon({ method: c.method, params: c.params }));

function diff(want: string[], got: string[]): string {
  return (
    want.map((w, i) => (w === got[i] ? `  = ${w.slice(0, 160)}` : `  - ${w}\n  + ${got[i]}`)).join('\n') +
    (got.length > want.length ? '\n' + got.slice(want.length).map((g) => `  + ${g}`).join('\n') : '')
  );
}

// Returns the differences (empty when the bots behaved the same) and the final DB.
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export async function replay(sc: any): Promise<{ problems: string[]; db: Record<string, unknown[][]>; maxQueries: number }> {
  await resetDb();
  const tg = new FakeTelegram();
  const counter = { n: 0 };
  const db = countingDb(env.DB, counter);
  let maxQueries = 0;
  const api = new Api(tg, async (id) => {
    const chat = await chats.getByTgId(db, id);
    return Boolean(chat && chat.status === 'active' && chat.silent);
  });
  const script = new ScriptedAi();
  let now = 0;
  const alerts = new DownAlerts(db, 'Europe/Kyiv', () => now, (text) => api.sendMessage(ADMIN_ID, text));
  const ai = makeAi(script.transports(), script.budget(), alerts);
  let sids = 0;
  const newSid = () => `sid${String(++sids).padStart(7, '0')}`;

  const problems: string[] = [];
  for (const [n, step] of (sc.steps as any[]).entries()) {
    tg.calls = [];
    tg.expected = step.calls;
    script.load(step.ai);
    now = Date.parse(step.now);
    let error: string | null = null;
    try {
      counter.n = 0;
      if (step.tick) await runTick({ db, api, ai, charts: fakeCharts, now });
      else await handleUpdate({ db, api, adminId: ADMIN_ID, now, ai, charts: fakeCharts, newSid }, step.update);
    } catch (e) {
      error = String(e);
    }
    maxQueries = Math.max(maxQueries, counter.n);
    const got = callStrings(tg.calls);
    const want = callStrings(step.calls);
    const gotAi = script.log.map(canon);
    const wantAi = ((step.ai_calls ?? []) as unknown[]).map(canon);
    if (canon(got) !== canon(want) || canon(gotAi) !== canon(wantAi) || Boolean(error) !== Boolean(step.error)) {
      const m = step.update?.message;
      const what = m?.text ?? (m ? Object.keys(m).filter((k) => ['voice', 'photo', 'document'].includes(k)) : (step.tick ? 'TICK' : step.update.callback_query?.data));
      problems.push(
        `step ${n} ${JSON.stringify(what)} error=${error} (py ${step.error})\n${diff(want, got)}` +
          (canon(gotAi) !== canon(wantAi) ? `\n AI calls:\n${diff(wantAi, gotAi)}` : ''),
      );
      if (problems.length >= 3) break;
    }
  }
  return { problems, db: await dumpDb(), maxQueries };
}
