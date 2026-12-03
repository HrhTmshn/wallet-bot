// Expected texts were rendered by the Python bot (v_0.34.0) from the same sample data.
import { env } from 'cloudflare:test';
import { beforeAll, describe, expect, it } from 'vitest';
import { parseIso } from '../src/core/clock.ts';
import type { Chat } from '../src/domain/models.ts';
import { renderBalance, renderDay, renderMonth, renderSavings, renderWeek } from '../src/reports/reports.ts';
import { renderCardText, renderListPage } from '../src/reports/txList.ts';
import * as chats from '../src/storage/chats.ts';
import * as txRepo from '../src/storage/transactions.ts';
import data from './fixtures/sample-data.json';
import expected from './fixtures/sample-expected.json';
import { type Fixture, loadFixture } from './load-fixture.ts';

interface Case {
  chat: number;
  variant: string;
  cmd: string;
  text: string;
  now?: string;
  page?: number;
  tx?: number;
  kb?: unknown;
}

const VARIANTS: Record<string, Partial<Chat>> = {
  base: {},
  hide: { hideAmounts: true },
  hidesav: { hideSavings: true },
  showsav: { hideSavings: false },
  pd_none: { payDay: null },
  pd31: { payDay: 31 },
  cap_small: { maxDailyPlan: 0.5 },
};

const RENDER = { day: renderDay, week: renderWeek, month: renderMonth, balance: renderBalance, savings: renderSavings };

beforeAll(() => loadFixture(data as Fixture));

async function chatFor(c: Case): Promise<Chat> {
  const chat = await chats.getById(env.DB, c.chat);
  return { ...chat!, ...VARIANTS[c.variant] };
}

const cases = expected as Case[];
const reports = cases.filter((c) => c.cmd in RENDER);

describe('reports', () => {
  it.each(reports.map((c) => [`${c.cmd} chat ${c.chat} ${c.variant} ${c.now}`, c] as const))('%s', async (_, c) => {
    const render = RENDER[c.cmd as keyof typeof RENDER];
    expect(await render(env.DB, await chatFor(c), parseIso(c.now!))).toBe(c.text);
  });
});

describe('/transactions', () => {
  it.each(cases.filter((c) => c.cmd === 'txlist').map((c) => [`chat ${c.chat} ${c.variant} page ${c.page}`, c] as const))(
    'list %s',
    async (_, c) => {
      const page = await renderListPage(env.DB, await chatFor(c), c.page!);
      expect(page).toEqual({ text: c.text, keyboard: c.kb });
    },
  );

  it.each(cases.filter((c) => c.cmd === 'card').map((c) => [`tx ${c.tx} ${c.variant}`, c] as const))(
    'card %s',
    async (_, c) => {
      const tx = await txRepo.getById(env.DB, c.tx!);
      expect(await renderCardText(env.DB, await chatFor(c), tx!)).toBe(c.text);
    },
  );
});
