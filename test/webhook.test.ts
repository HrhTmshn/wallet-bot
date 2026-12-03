import { env } from 'cloudflare:test';
import { describe, expect, it } from 'vitest';
import worker, { fromTelegram, safeEqual } from '../src/index.ts';

const URL_ = 'https://wallet.example/tg/webhook';

function post(headers: Record<string, string>, body = '{"update_id":1}'): Request {
  return new Request(URL_, { method: 'POST', headers: { 'content-type': 'application/json', ...headers }, body });
}

describe('webhook', () => {
  it('rejects a request without the secret', async () => {
    const res = await worker.fetch(post({ 'CF-Connecting-IP': '149.154.167.1' }), env);
    expect(res.status).toBe(403);
  });

  it('rejects a wrong secret', async () => {
    const res = await worker.fetch(
      post({ 'X-Telegram-Bot-Api-Secret-Token': 'nope', 'CF-Connecting-IP': '149.154.167.1' }),
      env,
    );
    expect(res.status).toBe(403);
  });

  it('rejects the right secret from outside Telegram', async () => {
    const res = await worker.fetch(
      post({ 'X-Telegram-Bot-Api-Secret-Token': env.TG_WEBHOOK_SECRET, 'CF-Connecting-IP': '8.8.8.8' }),
      env,
    );
    expect(res.status).toBe(403);
  });

  it('accepts Telegram', async () => {
    const res = await worker.fetch(
      post({ 'X-Telegram-Bot-Api-Secret-Token': env.TG_WEBHOOK_SECRET, 'CF-Connecting-IP': '91.108.6.10' }),
      env,
    );
    expect(res.status).toBe(200);
  });

  it('answers 404 elsewhere', async () => {
    expect((await worker.fetch(new Request('https://wallet.example/'), env)).status).toBe(404);
    expect((await worker.fetch(new Request(URL_), env)).status).toBe(404);
  });
});

it('knows the Telegram address ranges', () => {
  expect(fromTelegram('149.154.160.1')).toBe(true);
  expect(fromTelegram('149.154.175.254')).toBe(true);
  expect(fromTelegram('149.154.176.1')).toBe(false);
  expect(fromTelegram('91.108.4.1')).toBe(true);
  expect(fromTelegram('91.108.8.1')).toBe(false);
  expect(fromTelegram('::1')).toBe(false);
  expect(fromTelegram(null)).toBe(false);
});

it('compares secrets of any length', () => {
  expect(safeEqual('abc', 'abc')).toBe(true);
  expect(safeEqual('abc', 'abd')).toBe(false);
  expect(safeEqual('abc', 'abcd')).toBe(false);
  expect(safeEqual('', '')).toBe(true);
});
