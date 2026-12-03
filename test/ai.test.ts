import { env } from 'cloudflare:test';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AIBadResponse, AIProviderDown, AIProviderError, AIRateLimited, type Budget } from '../src/ai/errors.ts';
import { geminiHttpGenerate } from '../src/ai/gemini.ts';
import { groqHttpChat, groqHttpTranscribe } from '../src/ai/groq.ts';
import { DownAlerts, makeAi } from '../src/ai/index.ts';
import { withRetries } from '../src/ai/retry.ts';
import { dumpTxs, loadTxs, parseIntent, parseSearchFilter, ValidationError } from '../src/ai/schemas.ts';
import { fmtG, pyRepr } from '../src/core/num.ts';
import { PyFloat, pyDumps } from '../src/core/pyjson.ts';
import { parsePydanticDatetime, pydanticIso, pyIsoformat } from '../src/core/pytime.ts';

// [value, repr(value), format(value, "g")] from Python 3.13
const FLOATS: [number, string, string][] = [
  [0.0, '0.0', '0'], [-0.0, '-0.0', '-0'], [1.0, '1.0', '1'], [76.0, '76.0', '76'], [76.5, '76.5', '76.5'],
  [0.1, '0.1', '0.1'], [0.0001, '0.0001', '0.0001'], [9.9e-5, '9.9e-05', '9.9e-05'], [1e-5, '1e-05', '1e-05'],
  [1.5e16, '1.5e+16', '1.5e+16'], [1e16, '1e+16', '1e+16'], [9999999999999998.0, '9999999999999998.0', '1e+16'],
  [123456.0, '123456.0', '123456'], [1234567.0, '1234567.0', '1.23457e+06'], [100.0, '100.0', '100'],
  [1e21, '1e+21', '1e+21'], [2.5e-7, '2.5e-07', '2.5e-07'], [333.33, '333.33', '333.33'], [1234.565, '1234.565', '1234.57'],
  [99999.95, '99999.95', '99999.9'], [999999.5, '999999.5', '1e+06'], [1.234e-5, '1.234e-05', '1.234e-05'],
  [-5.5, '-5.5', '-5.5'], [1e15, '1000000000000000.0', '1e+15'], [123456789012345.6, '123456789012345.6', '1.23457e+14'],
  [7243.6287, '7243.6287', '7243.63'], [9413.0042, '9413.0042', '9413'], [42451.9189, '42451.9189', '42451.9'],
  [63891.35, '63891.35', '63891.3'], [52519.65, '52519.65', '52519.7'], [59436.9877, '59436.9877', '59437'],
];

describe('Python number formatting', () => {
  it.each(FLOATS)('%d', (x, repr, g) => {
    expect(pyRepr(x)).toBe(repr);
    expect(fmtG(x)).toBe(g);
  });

  it('dumps JSON like json.dumps', () => {
    const v = [{ kind: 'expense', amount: new PyFloat(76), category_name: 'Еда "1" \\ /', is_new_category: false, is_lump_sum: true, occurred_at: null, note: '🍕\ttab\nnl\x7f\x01' }];
    expect(pyDumps(v)).toBe(
      '[{"kind": "expense", "amount": 76.0, "category_name": "\\u0415\\u0434\\u0430 \\"1\\" \\\\ /", "is_new_category": false, ' +
        '"is_lump_sum": true, "occurred_at": null, "note": "\\ud83c\\udf55\\ttab\\nnl\\u007f\\u0001"}]',
    );
  });
});

describe('pydantic datetimes', () => {
  // input -> model_dump(mode="json"), null where pydantic refuses it
  const cases: [unknown, string | null][] = [
    ['2026-06-15T10:00:00+03:00', '2026-06-15T07:00:00Z'],
    ['2026-06-15T10:00:00.5+03:00', '2026-06-15T07:00:00.500000Z'],
    ['2026-06-15', null],
    ['2026-06-15T10:00Z', '2026-06-15T10:00:00Z'],
    ['2026-06-15 10:00:00+0300', '2026-06-15T07:00:00Z'],
    ['2026-06-15T10:00:00.123456789+03:00', '2026-06-15T07:00:00.123456Z'],
    ['2026-06-15T10:00:00-05:30', '2026-06-15T15:30:00Z'],
    ['2026-06-15t10:00:00z', '2026-06-15T10:00:00Z'],
    ['2026-02-30T10:00:00Z', null],
    ['2026-06-15T25:00:00Z', null],
    ['x', null],
    [1750000000, '2025-06-15T15:06:40Z'],
    ['1750000000', '2025-06-15T15:06:40Z'],
    [1750000000123, '2025-06-15T15:06:40.123000Z'],
    [1750000000.5, '2025-06-15T15:06:40.500000Z'],
  ];
  it.each(cases)('%s', (input, want) => {
    const p = parsePydanticDatetime(input);
    expect(p && p.aware ? pydanticIso(p.us) : null).toBe(want);
  });

  it('writes isoformat()', () => {
    expect(pyIsoformat(Date.UTC(2026, 5, 15, 7) * 1000)).toBe('2026-06-15T07:00:00+00:00');
    expect(pyIsoformat(Date.UTC(2026, 5, 15, 7) * 1000 + 250_000)).toBe('2026-06-15T07:00:00.250000+00:00');
  });
});

describe('AI answer validation (as pydantic)', () => {
  const ok = (s: string) => parseIntent(s);
  it('accepts lax values', () => {
    expect(ok('{"confidence":0.5}')).toEqual({ transactions: [], clarification_needed: null, confidence: 0.5 });
    const t = ok('{"transactions":[{"kind":"expense","amount":" 12.5 ","category_name":"x","is_lump_sum":"yes","is_new_category":1.0,"extra":1}],"confidence":"0.7"}');
    expect(t.transactions[0]).toMatchObject({ amount: 12.5, is_lump_sum: true, is_new_category: true, occurred_at: null, note: null });
    expect(t.confidence).toBe(0.7);
    expect(ok('{"transactions":[{"kind":"expense","amount":true,"category_name":"x"}],"confidence":"1_000"}').confidence).toBe(1000);
  });

  it.each([
    '{"transactions":[{"kind":"expense","amount":" 12,5 ","category_name":"x"}],"confidence":1}',
    '{"transactions":[{"kind":"Expense","amount":1,"category_name":"x"}],"confidence":1}',
    '{"transactions":[{"kind":"expense","amount":1,"category_name":5}],"confidence":1}',
    '{"transactions":[{"kind":"expense","amount":1,"category_name":"x","is_lump_sum":2}],"confidence":1}',
    '{"transactions":[{"kind":"expense","amount":1,"category_name":"x","occurred_at":"2026-06-15"}],"confidence":1}',
    '{"transactions":null,"confidence":1}',
    '[]',
    'not json',
  ])('rejects %s', (s) => {
    expect(() => parseIntent(s)).toThrow(ValidationError);
  });

  it('checks search filters', () => {
    expect(parseSearchFilter('{}').note_keywords).toEqual([]);
    expect(parseSearchFilter('{"note_keywords":["a"],"amount_min":"5"}').amount_min).toBe(5);
    expect(() => parseSearchFilter('{"note_keywords":null}')).toThrow(ValidationError);
  });

  it('round-trips the stored preview JSON', () => {
    const raw =
      '[{"kind": "expense", "amount": 150.0, "category_name": "\\u0422\\u0430\\u043a\\u0441\\u0438", "is_new_category": true, ' +
      '"is_lump_sum": false, "occurred_at": "2026-11-12T07:30:00.123456Z", "note": null}]';
    expect(dumpTxs(loadTxs(raw))).toBe(raw);
  });
});

function budget(remaining = 60_000): Budget & { slept: number[] } {
  const slept: number[] = [];
  return { slept, remainingMs: () => remaining, sleep: async (ms) => void slept.push(ms) };
}

const json = (body: unknown, status = 200, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json', ...headers } });

describe('GROQ over HTTP', () => {
  afterEach(() => vi.restoreAllMocks());

  it('sends the request like the SDK did', async () => {
    const fetch = vi.spyOn(globalThis, 'fetch').mockResolvedValue(json({ choices: [{ message: { content: '{"a":1}' } }] }));
    const chat = groqHttpChat('key', budget());
    expect(await chat({ messages: [{ role: 'user', content: 'hi' }], temperature: 0.2, json: true })).toBe('{"a":1}');
    const [url, init] = fetch.mock.calls[0]!;
    expect(url).toBe('https://api.groq.com/openai/v1/chat/completions');
    expect((init!.headers as Record<string, string>).authorization).toBe('Bearer key');
    expect(JSON.parse(init!.body as string)).toEqual({
      model: 'openai/gpt-oss-120b',
      reasoning_effort: 'low',
      include_reasoning: false,
      messages: [{ role: 'user', content: 'hi' }],
      response_format: { type: 'json_object' },
      temperature: 0.2,
    });
  });

  it('maps errors after its own short retries', async () => {
    const b = budget();
    vi.spyOn(globalThis, 'fetch').mockImplementation(async () => json({ error: 'slow down' }, 429, { 'retry-after': '2' }));
    await expect(groqHttpChat('k', b)({ messages: [], temperature: 0, json: true })).rejects.toBeInstanceOf(AIRateLimited);
    expect(b.slept).toEqual([2000, 2000]);

    vi.spyOn(globalThis, 'fetch').mockImplementation(async () => json({ error: 'no model' }, 404));
    await expect(groqHttpChat('k', budget())({ messages: [], temperature: 0, json: true })).rejects.toBeInstanceOf(AIProviderDown);

    vi.spyOn(globalThis, 'fetch').mockImplementation(async () => json({ error: 'boom' }, 500));
    const err = await groqHttpChat('k', budget())({ messages: [], temperature: 0, json: true }).catch((e) => e);
    expect(err).toBeInstanceOf(AIProviderError);
    expect(err).not.toBeInstanceOf(AIRateLimited);

    vi.spyOn(globalThis, 'fetch').mockRejectedValue(new TypeError('network'));
    await expect(groqHttpChat('k', budget())({ messages: [], temperature: 0, json: true })).rejects.toBeInstanceOf(AIRateLimited);
  });

  it('gives up when the time is out', async () => {
    const fetch = vi.spyOn(globalThis, 'fetch');
    await expect(groqHttpChat('k', budget(0))({ messages: [], temperature: 0, json: true })).rejects.toBeInstanceOf(AIRateLimited);
    expect(fetch).not.toHaveBeenCalled();
  });

  it('transcribes with Whisper', async () => {
    const fetch = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(' купил хлеб \n'));
    expect(await groqHttpTranscribe('k', budget())(new Uint8Array([1, 2]), 'audio/ogg', 'ru')).toBe(' купил хлеб \n');
    const form = fetch.mock.calls[0]![1]!.body as FormData;
    expect([form.get('model'), form.get('language'), form.get('response_format'), (form.get('file') as File).name]).toEqual([
      'whisper-large-v3',
      'ru',
      'text',
      'voice.ogg',
    ]);
  });
});

describe('Gemini over HTTP', () => {
  afterEach(() => vi.restoreAllMocks());

  it('sends the schema and joins the answer text', async () => {
    const fetch = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      json({ candidates: [{ content: { parts: [{ text: 'thinking', thought: true }, { text: '{"a"' }, { text: ':1}' }] } }] }),
    );
    const gen = geminiHttpGenerate('key', budget());
    expect(await gen({ system: 'S', parts: [{ text: 'U' }], temperature: 0.2, schema: 'ExtractedIntent' })).toBe('{"a":1}');
    const [url, init] = fetch.mock.calls[0]!;
    expect(url).toBe('https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent');
    const body = JSON.parse(init!.body as string);
    expect(body.systemInstruction).toEqual({ role: 'user', parts: [{ text: 'S' }] });
    expect(body.generationConfig.responseMimeType).toBe('application/json');
    expect(body.generationConfig.responseSchema.required).toEqual(['confidence']);
  });

  it('maps errors', async () => {
    const cases: [number, string, unknown][] = [
      [429, 'quota', AIRateLimited],
      [503, 'overloaded', AIRateLimited],
      [404, 'no model', AIProviderDown],
      [400, 'API key not valid', AIProviderDown],
      [400, 'bad request', AIProviderError],
    ];
    for (const [status, text, cls] of cases) {
      vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(text, { status }));
      const err = await geminiHttpGenerate('k', budget())({ system: '', parts: [], temperature: 0 }).catch((e) => e);
      expect(err, `${status} ${text}`).toBeInstanceOf(cls);
    }
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(json({ candidates: [] }));
    expect(await geminiHttpGenerate('k', budget())({ system: '', parts: [], temperature: 0 })).toBeNull();
  });
});

describe('retries and alerts', () => {
  it('retries busy services 3/5/7 s while time allows', async () => {
    const b = budget();
    let n = 0;
    const call = async () => {
      if (++n < 4) throw new AIRateLimited('busy');
      return 'ok';
    };
    expect(await withRetries(call, 'x', b)).toBe('ok');
    expect(b.slept).toEqual([3000, 5000, 7000]);

    const short = budget(6000);
    await expect(withRetries(async () => Promise.reject(new AIRateLimited('busy')), 'x', short)).rejects.toBeInstanceOf(AIRateLimited);
    expect(short.slept).toEqual([]);
    await expect(withRetries(async () => Promise.reject(new AIBadResponse('bad')), 'x', budget())).rejects.toBeInstanceOf(AIBadResponse);
  });

  it('tells the admin once a day per service', async () => {
    const sent: string[] = [];
    let now = Date.parse('2026-11-12T21:00:00Z');
    const alerts = new DownAlerts(env.DB, 'Europe/Kyiv', () => now, async (t) => sent.push(t));
    await alerts.report('GROQ', new AIProviderDown('gone'));
    await alerts.report('GROQ', new AIProviderDown('gone'));
    await alerts.report('Gemini', new AIProviderDown('gone'));
    now = Date.parse('2026-11-12T22:30:00Z'); // past midnight in Kyiv
    await alerts.report('GROQ', new AIProviderDown('x'.repeat(301)));
    expect(sent.length).toBe(3);
    expect(sent[2]).toContain(`Ошибка: ${'x'.repeat(300)}…`);
  });
});

describe('GROQ first, Gemini as fallback', () => {
  type Answer = string | null | Error;
  function ai(groq: Answer, gemini: Answer) {
    const calls: string[] = [];
    const sent: string[] = [];
    const reply = (name: string, a: Answer) => async () => {
      calls.push(name);
      if (a instanceof Error) throw a;
      return a;
    };
    const alerts = new DownAlerts(env.DB, 'Europe/Kyiv', () => Date.parse('2026-03-01T10:00:00Z'), async (t) => sent.push(t));
    const transports = { groqChat: reply('groq', groq), geminiGenerate: reply('gemini', gemini), groqTranscribe: async () => '' };
    return { ai: makeAi(transports, budget(), alerts), calls, sent };
  }

  it('uses GROQ when it answers', async () => {
    const t = ai(' совет ', 'gemini');
    expect(await t.ai.advise('x')).toBe('совет');
    expect(t.calls).toEqual(['groq']);
  });

  it.each([
    ['busy', new AIRateLimited('busy')],
    ['empty answer', null],
    ['other failure', new AIProviderError('500')],
  ])('falls back to Gemini when GROQ is %s', async (_, failure) => {
    const t = ai(failure, 'от gemini');
    expect(await t.ai.advise('x')).toBe('от gemini');
    expect(t.calls.at(-1)).toBe('gemini');
    expect(t.sent).toEqual([]);
  });

  it('a dead GROQ alerts the admin and still falls back', async () => {
    const t = ai(new AIProviderDown('model removed'), 'от gemini');
    expect(await t.ai.advise('x')).toBe('от gemini');
    expect(t.sent.length).toBe(1);
    expect(t.sent[0]).toContain('GROQ');
  });

  it('when both fail the error reaches the caller', async () => {
    const t = ai(new AIRateLimited('busy'), new AIBadResponse('bad'));
    await expect(t.ai.advise('x')).rejects.toBeInstanceOf(AIProviderError);
  });

  it('a bug is not hidden by the fallback', async () => {
    const t = ai(new TypeError('bug'), 'от gemini');
    await expect(t.ai.advise('x')).rejects.toBeInstanceOf(TypeError);
    expect(t.calls).toEqual(['groq']);
  });
});
