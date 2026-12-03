import { env } from 'cloudflare:test';
import { describe, expect, it, vi } from 'vitest';
import type { Ai } from '../src/ai/index.ts';
import { toIso } from '../src/core/clock.ts';
import { fixed0, groupedInt, pyRound } from '../src/core/num.ts';
import type { Chat } from '../src/domain/models.ts';
import { asciiBreakdown, type ChartSpec, svgBreakdown, svgPlan } from '../src/reports/charts.ts';
import { ChartsOff, guardedRenderer } from '../src/reports/render.ts';
import { sendReport } from '../src/reports/reportSender.ts';
import { drawPng } from '../src/reports/resvg.ts';
import { cleanup, runTick, shouldFire } from '../src/reports/scheduler.ts';
import * as chats from '../src/storage/chats.ts';
import { Api, HttpTransport, InputFile, type Params, type Transport } from '../src/telegram/api.ts';
import { fakeCharts } from './replay.ts';

const NBSP = ' ';
const T = (iso: string) => Date.parse(iso);

describe('Python number formatting', () => {
  it.each([
    [0.5, '0'],
    [1.5, '2'],
    [2.5, '2'],
    [-2.5, '-2'],
    [-0.4, '-0'],
    [-0, '-0'],
    [1234.49, '1234'],
  ])('f"{%s:.0f}" = %s', (x, want) => expect(fixed0(x)).toBe(want));

  it('groups thousands like f"{x:,.0f}"', () => {
    expect(groupedInt(1234567.5)).toBe(`1${NBSP}234${NBSP}568`);
    expect(groupedInt(-30000)).toBe(`-30${NBSP}000`);
    expect(groupedInt(999)).toBe('999');
    expect(pyRound(10 * 0.25)).toBe(2);
  });
});

function chat(over: Partial<Chat> = {}): Chat {
  return {
    id: 1, telegramChatId: -1, kind: 'group', title: null, status: 'active', currency: 'UAH',
    timezone: 'Europe/Kyiv', createdAt: '', approvedAt: null, payDay: null, maxDailyPlan: null,
    hideAmounts: false, silent: false, hideSavings: false, chartTheme: 'light', ...over,
  };
}

describe('shouldFire', () => {
  // 2026-11-16 is a Monday; Kyiv is UTC+2 in November.
  it('waits for the time and sends once a day', () => {
    expect(shouldFire(chat(), 'day', 21, 0, T('2026-11-12T18:59:00Z'), null)).toEqual([false, 0]);
    expect(shouldFire(chat(), 'day', 21, 0, T('2026-11-12T19:00:00Z'), null)).toEqual([true, 0]);
    expect(shouldFire(chat(), 'day', 21, 0, T('2026-11-12T21:00:00Z'), T('2026-11-12T19:00:00Z'))).toEqual([false, 0]);
    expect(shouldFire(chat(), 'day', 0, 30, T('2026-11-12T22:30:00Z'), T('2026-11-12T19:00:00Z'))).toEqual([true, 0]);
  });

  it('sends the week on Monday and the month on pay day', () => {
    expect(shouldFire(chat(), 'week', 9, 0, T('2026-11-16T07:00:00Z'), null)).toEqual([true, 1]);
    expect(shouldFire(chat(), 'week', 9, 0, T('2026-11-17T07:00:00Z'), null)).toEqual([false, 1]);
    expect(shouldFire(chat(), 'month', 9, 0, T('2026-12-01T07:00:00Z'), null)).toEqual([true, 1]);
    // pay day 31 falls on the last day of a short month
    expect(shouldFire(chat({ payDay: 31 }), 'month', 9, 0, T('2027-02-28T07:00:00Z'), null)).toEqual([true, 1]);
    expect(shouldFire(chat({ payDay: 31 }), 'month', 9, 0, T('2027-02-27T07:00:00Z'), null)).toEqual([false, 1]);
  });
});

class Recorder implements Transport {
  calls: { method: string; params: Params }[] = [];
  async call(method: string, params: Params): Promise<unknown> {
    this.calls.push({ method, params });
    if (method === 'sendMediaGroup') return [];
    return { message_id: this.calls.length, date: 0, chat: { id: params.chat_id, type: 'group' } };
  }
  async download(): Promise<Uint8Array> {
    return new Uint8Array();
  }
}

const ai = { advise: async () => 'Совет.' } as unknown as Ai;

async function addChat(id: number, payDay: number | null = null): Promise<Chat> {
  await env.DB.prepare(
    `INSERT INTO chats (id, telegram_chat_id, kind, status, currency, timezone, created_at, pay_day)
     VALUES (?, ?, 'group', 'active', 'UAH', 'Europe/Kyiv', '2026-01-01T00:00:00+00:00', ?)`,
  )
    .bind(id, -id, payDay)
    .run();
  await env.DB.prepare(
    `INSERT INTO categories (id, chat_id, name, kind, created_at) VALUES (?, ?, 'Еда', 'expense', '2026-01-01T00:00:00+00:00')`,
  )
    .bind(id, id)
    .run();
  return (await chats.getById(env.DB, id))!;
}

async function addExpense(chatId: number, amount: number, at: string): Promise<void> {
  await env.DB.prepare(
    `INSERT INTO transactions (chat_id, category_id, amount, kind, occurred_at, source, created_at)
     VALUES (?, ?, ?, 'expense', ?, 'text', ?)`,
  )
    .bind(chatId, chatId, amount, toIso(T(at)), toIso(T(at)))
    .run();
}

describe('auto-report tick', () => {
  it('sends one due report per run and marks it before sending', async () => {
    await addChat(501);
    await addExpense(501, 100, '2026-11-16T10:00:00Z');
    await env.DB.batch([
      env.DB.prepare("INSERT INTO report_schedule (chat_id, period, hour, minute) VALUES (501, 'day', 21, 0)"),
      env.DB.prepare("INSERT INTO report_schedule (chat_id, period, hour, minute) VALUES (501, 'week', 21, 0)"),
    ]);
    const tg = new Recorder();
    const api = new Api(tg, async () => false);
    const d = { db: env.DB, api, ai, charts: fakeCharts, now: T('2026-11-16T19:00:00Z') }; // Monday 21:00
    await addExpense(501, 50, '2026-11-11T10:00:00Z');

    await runTick(d);
    expect(tg.calls.map((c) => c.method)).toEqual(['sendPhoto']);
    await runTick({ ...d, now: d.now + 60_000 });
    expect(tg.calls.map((c) => c.method)).toEqual(['sendPhoto', 'sendMediaGroup']);
    await runTick({ ...d, now: d.now + 120_000 });
    expect(tg.calls).toHaveLength(2);
    const { results } = await env.DB.prepare('SELECT period FROM report_sent_state WHERE chat_id = 501 ORDER BY period').all();
    expect(results.map((r) => r.period)).toEqual(['day', 'week']);
  });
});

describe('chart drawing guard', () => {
  const reset = () => env.DB.prepare('DELETE FROM chart_guard').run();
  const spec: ChartSpec = { chart: 'breakdown', title: 't', theme: 'light', currency: 'UAH', rows: [['Еда', 1, 0]] };

  it('draws and clears its mark, also when drawing throws', async () => {
    await reset();
    const ok = guardedRenderer(env.DB, () => 1000, async () => new Uint8Array([1]));
    expect(await ok([spec, spec])).toHaveLength(2);
    const bad = guardedRenderer(env.DB, () => 2000, async () => {
      throw new Error('boom');
    });
    await expect(bad([spec])).rejects.toThrow('boom');
    const row = await env.DB.prepare('SELECT started_at, text_until FROM chart_guard').first();
    expect(row).toEqual({ started_at: null, text_until: null });
  });

  it('switches to text for a day after a drawing was cut off', async () => {
    await reset();
    await env.DB.prepare('INSERT INTO chart_guard (id, started_at) VALUES (1, ?)').bind(1000).run();
    const draw = vi.fn(async () => new Uint8Array([1]));
    let now = 1000 + 60_000;
    const r = guardedRenderer(env.DB, () => now, draw);
    expect(await r([spec])).toHaveLength(1); // a minute old: maybe still drawing elsewhere
    await env.DB.prepare('UPDATE chart_guard SET started_at = 1000').run();
    now = 1000 + 180_000;
    await expect(r([spec])).rejects.toBeInstanceOf(ChartsOff);
    now += 23 * 3_600_000;
    await expect(r([spec])).rejects.toBeInstanceOf(ChartsOff);
    now += 2 * 3_600_000;
    expect(await r([spec])).toHaveLength(1);
    expect(draw).toHaveBeenCalledTimes(2);
  });
});

describe('report without charts', () => {
  it('sends the text breakdown and the advice', async () => {
    const c = await addChat(502);
    await addExpense(502, 120, '2026-11-12T10:00:00Z');
    const tg = new Recorder();
    const charts = async () => {
      throw new ChartsOff('off');
    };
    const sent = await sendReport({ db: env.DB, api: new Api(tg, async () => false), ai, charts, now: T('2026-11-12T12:00:00Z') }, c, 'day', 0);
    expect(sent).toBe(true);
    expect(tg.calls.map((x) => x.params.text)).toEqual([
      `📊 Расходы по категориям (12.11)\nЕда: ██████████ 100% (120 UAH)`,
      '🧮 Совет.',
    ]);
  });

  it('shows the breakdown under a spoiler when amounts are hidden', async () => {
    expect(asciiBreakdown([['A & B', 3, 0], ['C', 1, 0]], 'UAH')).toBe('A & B: ████████·· 75% (3 UAH)\nC: ██········ 25% (1 UAH)');
    const c = { ...(await addChat(503)), hideAmounts: true };
    await addExpense(503, 5, '2026-11-12T10:00:00Z');
    const tg = new Recorder();
    const charts = async () => {
      throw new Error('x');
    };
    await sendReport({ db: env.DB, api: new Api(tg, async () => false), ai, charts, now: T('2026-11-12T12:00:00Z') }, c, 'day', 0);
    expect(tg.calls[0]!.params).toMatchObject({ parse_mode: 'HTML', text: '<tg-spoiler>📊 Расходы по категориям (12.11)\nЕда: ██████████ 100% (5 UAH)</tg-spoiler>' });
    expect(tg.calls[1]!.params).toMatchObject({ parse_mode: 'HTML', text: '🧮 <tg-spoiler>Совет.</tg-spoiler>' });
  });
});

describe('drawing', () => {
  const plan: ChartSpec = {
    chart: 'plan', title: 'Дневной план и факт (10.11 – 09.12)', theme: 'dark',
    days: Array.from({ length: 20 }, (_, i) => `${String(i + 1).padStart(2, '0')}.11`),
    plan: Array.from({ length: 20 }, (_, i) => 700 - i * 5),
    actual: Array.from({ length: 20 }, (_, i) => (i * 397) % 900),
    events: [[0, [[`↑ +22${NBSP}000`, 'income']]], [3, [[`↓ −7${NBSP}000`, 'save']]]],
  };

  it('escapes names in the SVG', () => {
    const svg = svgBreakdown({ chart: 'breakdown', title: 'x', theme: 'nope', currency: 'UAH', rows: [['Дом & <Ко>', 10, 5]] });
    expect(svg).toContain('Дом &amp; &lt;Ко&gt;');
    expect(svg).toContain('fill="#ffffff"'); // unknown theme -> light
    expect(svgPlan(plan)).toContain('события: ');
  });

  it('renders PNGs with resvg', async () => {
    const breakdown: ChartSpec = { chart: 'breakdown', title: 'Расходы', theme: 'light', currency: 'UAH', rows: [['Еда', 9650, 0], ['Одежда', 0, 3900]] };
    for (const svg of [svgBreakdown(breakdown), svgPlan(plan)]) {
      const png = await drawPng(svg);
      expect([...png.slice(0, 4)]).toEqual([0x89, 0x50, 0x4e, 0x47]);
      expect(png.length).toBeGreaterThan(5000);
    }
  });
});

describe('uploads', () => {
  it('sends photos as multipart with attach:// in media groups', async () => {
    const seen: FormData[] = [];
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(async (_url, init) => {
      seen.push(init!.body as FormData);
      return new Response(JSON.stringify({ ok: true, result: [] }));
    });
    try {
      const api = new Api(new HttpTransport('t'), async () => true);
      await api.sendMediaGroup(-5, [
        { media: new InputFile(new Uint8Array([1, 2]), 'chart0.png'), opts: { has_spoiler: false, caption: 'c' } },
        { media: new InputFile(new Uint8Array([3]), 'chart1.png'), opts: { has_spoiler: false } },
      ]);
      await api.sendPhoto(-5, new InputFile(new Uint8Array([4]), 'chart.png'), { has_spoiler: true });
    } finally {
      fetchMock.mockRestore();
    }
    const [group, photo] = seen as [FormData, FormData];
    expect(JSON.parse(group.get('media') as string)).toEqual([
      { type: 'photo', media: 'attach://file0', has_spoiler: false, caption: 'c' },
      { type: 'photo', media: 'attach://file1', has_spoiler: false },
    ]);
    expect(group.get('disable_notification')).toBe('true');
    expect((group.get('file1') as File).size).toBe(1);
    expect((photo.get('photo') as File).name).toBe('chart.png');
    expect(photo.get('has_spoiler')).toBe('true');
  });
});

it('cleans up day-old previews and searches', async () => {
  const now = T('2026-11-12T12:00:00Z');
  await addChat(504);
  await env.DB.batch([
    env.DB.prepare("INSERT INTO pending_searches (chat_id, prompt_msg_id, created_at) VALUES (504, 1, '2026-11-11T11:59:59+00:00')"),
    env.DB.prepare("INSERT INTO pending_searches (chat_id, prompt_msg_id, created_at) VALUES (504, 2, '2026-11-11T12:00:00+00:00')"),
  ]);
  await cleanup(env.DB, now);
  const { results } = await env.DB.prepare('SELECT prompt_msg_id FROM pending_searches WHERE chat_id = 504').all();
  expect(results).toEqual([{ prompt_msg_id: 2 }]);
});
