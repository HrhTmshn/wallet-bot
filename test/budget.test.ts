// Budget rules: balances never go negative, and the daily plan.
import { env } from 'cloudflare:test';
import { describe, expect, it } from 'vitest';
import { checkConservation, checkTodaySpend, kindDelta, maxEditableAmount, todayPosition } from '../src/domain/budget.ts';
import type { TxKind } from '../src/domain/models.ts';
import * as categories from '../src/storage/categories.ts';
import * as chats from '../src/storage/chats.ts';
import * as txRepo from '../src/storage/transactions.ts';

const db = env.DB;
const T = (iso: string) => Date.parse(iso);
const CREATED = T('2026-01-01T00:00:00Z');

let nextTgId = 7000;
async function newChat(): Promise<number> {
  const tgId = nextTgId++;
  await chats.createPending(db, tgId, 'private', 'Test', CREATED);
  return (await chats.setStatus(db, tgId, 'active', CREATED))!.id;
}

const CAT: Record<TxKind, string> = {
  income: 'Зарплата',
  expense: 'Еда',
  saving: 'Накопления',
  withdrawal: 'Возврат из накоплений',
};

async function seed(chatId: number, kind: TxKind, amount: number, at: number, opts: { lump?: boolean; cat?: string } = {}) {
  const name = opts.cat ?? CAT[kind];
  const cat = (await categories.getByName(db, chatId, name)) ?? (await categories.create(db, chatId, name, kind, CREATED));
  await txRepo.create(db, { chatId, categoryId: cat.id, amount, kind, source: 'manual', occurredAt: at, isLumpSum: opts.lump }, CREATED);
}

describe('conservation', () => {
  const WHEN = T('2026-06-03T12:00:00Z');
  const TZ = 'Europe/Kyiv';
  const check = (chatId: number, items: [TxKind, number][], replace?: [TxKind, number]) =>
    checkConservation(db, chatId, TZ, null, items, WHEN, replace);

  // more withdrawn than saved, as in data from before validation existed:
  // wallet 6570, savings -4400
  async function legacyNegativeSavings(chatId: number) {
    await seed(chatId, 'income', 3000, WHEN);
    await seed(chatId, 'expense', 830, WHEN);
    await seed(chatId, 'saving', 1000, WHEN);
    await seed(chatId, 'withdrawal', 5400, WHEN);
  }

  it('kind deltas', () => {
    expect(kindDelta('income', 10)).toEqual([10, 0]);
    expect(kindDelta('expense', 10)).toEqual([-10, 0]);
    expect(kindDelta('saving', 10)).toEqual([-10, 10]);
    expect(kindDelta('withdrawal', 10)).toEqual([10, -10]);
  });

  it('expense within the wallet passes, up to the exact boundary', async () => {
    const c = await newChat();
    await seed(c, 'income', 100, WHEN);
    expect((await check(c, [['expense', 50]])).ok).toBe(true);
    const exact = await check(c, [['expense', 100]]);
    expect(exact.ok).toBe(true);
    expect(exact.walletAfter).toBeCloseTo(0);
  });

  it('expense or saving over the wallet is blocked', async () => {
    const c = await newChat();
    await seed(c, 'income', 100, WHEN);
    const r = await check(c, [['expense', 150]]);
    expect(r).toMatchObject({ ok: false, violated: 'wallet' });
    expect(r.walletBase).toBeCloseTo(100);
    expect(await check(c, [['saving', 150]])).toMatchObject({ ok: false, violated: 'wallet' });
  });

  it('income never blocks', async () => {
    const c = await newChat();
    expect((await check(c, [['income', 99999]])).ok).toBe(true);
  });

  it('withdrawal is limited by savings', async () => {
    const c = await newChat();
    await seed(c, 'income', 200, WHEN);
    await seed(c, 'saving', 100, WHEN);
    const ok = await check(c, [['withdrawal', 100]]);
    expect(ok.ok).toBe(true);
    expect(ok.savingsAfter).toBeCloseTo(0);
    const bad = await check(c, [['withdrawal', 150]]);
    expect(bad).toMatchObject({ ok: false, violated: 'savings' });
    expect(bad.savingsBase).toBeCloseTo(100);
  });

  it('a receipt is checked as a whole', async () => {
    const c = await newChat();
    await seed(c, 'income', 100, WHEN);
    expect(await check(c, [['expense', 60], ['expense', 60]])).toMatchObject({ ok: false, violated: 'wallet' });
    expect((await check(c, [['expense', 50], ['expense', 50]])).ok).toBe(true);
  });

  it('editing takes the old amount out first', async () => {
    const c = await newChat();
    await seed(c, 'income', 5325, WHEN);
    await seed(c, 'expense', 25, WHEN);
    const over = await check(c, [['expense', 6000]], ['expense', 25]);
    expect(over.ok).toBe(false);
    expect(over.walletBase).toBeCloseTo(5325);
    const ceiling = await check(c, [['expense', 5325]], ['expense', 25]);
    expect(ceiling.ok).toBe(true);
    expect(ceiling.walletAfter).toBeCloseTo(0);
  });

  it('lowering a saving below what was withdrawn is blocked', async () => {
    const c = await newChat();
    await seed(c, 'income', 1000, WHEN);
    await seed(c, 'saving', 500, WHEN);
    await seed(c, 'withdrawal', 400, WHEN);
    expect(await check(c, [['saving', 50]], ['saving', 500])).toMatchObject({ ok: false, violated: 'savings' });
  });

  it('turning an income into an expense is blocked', async () => {
    const c = await newChat();
    await seed(c, 'income', 100, WHEN);
    expect(await check(c, [['expense', 100]], ['income', 100])).toMatchObject({ ok: false, violated: 'wallet' });
  });

  it('float noise within half a kopeck does not block', async () => {
    const c = await newChat();
    await seed(c, 'income', 100, WHEN);
    expect((await check(c, [['expense', 100.004]])).ok).toBe(true);
  });

  it('an old negative savings jar does not block unrelated operations', async () => {
    const c = await newChat();
    await legacyNegativeSavings(c);
    const expense = await check(c, [['expense', 500]]);
    expect(expense.ok).toBe(true);
    expect(expense.savingsAfter).toBeCloseTo(-4400);
    // over the wallet: the wallet is blamed, not the savings
    expect(await check(c, [['expense', 7000]])).toMatchObject({ ok: false, violated: 'wallet' });
    expect(await check(c, [['withdrawal', 100]])).toMatchObject({ ok: false, violated: 'savings' });
    const saving = await check(c, [['saving', 200]]);
    expect(saving.ok).toBe(true);
    expect(saving.savingsAfter).toBeCloseTo(-4200);
  });

  it('an already negative wallet does not block what makes it better', async () => {
    const c = await newChat();
    await seed(c, 'income', 100, WHEN);
    await seed(c, 'expense', 300, WHEN); // wallet -200
    await seed(c, 'saving', 0.01, WHEN);
    expect((await check(c, [['income', 50]])).ok).toBe(true);
    expect((await check(c, [['withdrawal', 0.01]])).ok).toBe(true);
    expect(await check(c, [['expense', 1]])).toMatchObject({ ok: false, violated: 'wallet' });
  });

  it('max editable amount per kind', () => {
    expect(maxEditableAmount(5325, 0, 'expense')).toBe(5325);
    expect(maxEditableAmount(5325, 0, 'saving')).toBe(5325);
    expect(maxEditableAmount(0, 700, 'withdrawal')).toBe(700);
    expect(maxEditableAmount(5325, 700, 'income')).toBeNull();
    expect(maxEditableAmount(-50, 0, 'expense')).toBe(0);
  });
});

describe('daily plan', () => {
  // UTC keeps the bounds simple: month = June, today = June 6.
  const TZ = 'UTC';
  const NOW = T('2026-06-06T12:00:00Z');
  const IN_PERIOD = T('2026-06-03T12:00:00Z');
  const IN_TODAY = T('2026-06-06T09:00:00Z');
  const PREV_CYCLE = T('2026-05-15T12:00:00Z');
  const DAYS = 25; // 12:00 June 6 → July 1 = ceil(24.5)

  const spend = (c: number, amount: number, cap: number | null = null) => checkTodaySpend(db, c, TZ, null, amount, NOW, cap);
  const position = (c: number) => todayPosition(db, c, TZ, null, NOW);

  it('warns only above the target, by how much', async () => {
    const c = await newChat();
    await seed(c, 'income', 15000, IN_PERIOD);
    const under = await spend(c, 100);
    expect(under.targetDay).toBeCloseTo(15000 / DAYS);
    expect(under).toMatchObject({ over: false, by: 0 });
    const over = await spend(c, 900);
    expect(over.over).toBe(true);
    expect(over.by).toBeCloseTo(900 - 15000 / DAYS);
  });

  it("counts what was already spent today, but not today's lump sums", async () => {
    const c = await newChat();
    await seed(c, 'income', 15000, IN_PERIOD);
    await seed(c, 'expense', 400, IN_TODAY);
    expect(await spend(c, 300)).toMatchObject({ todaySpent: 400, todayAfter: 700 });

    const d = await newChat();
    await seed(d, 'income', 15000, IN_PERIOD);
    await seed(d, 'expense', 5000, IN_TODAY, { lump: true });
    expect(await spend(d, 100)).toMatchObject({ todaySpent: 0, over: false });
    expect((await position(d)).todaySpent).toBe(0);
  });

  it('lump sums and savings lower the target, withdrawals raise it', async () => {
    const lump = await newChat();
    await seed(lump, 'income', 15000, IN_PERIOD);
    await seed(lump, 'expense', 3000, IN_PERIOD, { lump: true, cat: 'Одежда' });
    expect((await spend(lump, 0)).targetDay).toBeCloseTo(12000 / DAYS);

    const saved = await newChat();
    await seed(saved, 'income', 22000, IN_PERIOD);
    await seed(saved, 'saving', 7000, IN_PERIOD);
    expect((await spend(saved, 0)).targetDay).toBeCloseTo(15000 / DAYS);

    const back = await newChat();
    await seed(back, 'income', 10000, IN_PERIOD);
    await seed(back, 'withdrawal', 2000, IN_PERIOD);
    expect((await spend(back, 0)).targetDay).toBeCloseTo(12000 / DAYS);
  });

  it('no money means no target and no warning', async () => {
    const c = await newChat();
    expect(await spend(c, 99999)).toMatchObject({ targetDay: 0, over: false });
    expect(await position(c)).toMatchObject({ targetDay: 0, over: false });
  });

  it("today's position", async () => {
    const under = await newChat();
    await seed(under, 'income', 15000, IN_PERIOD);
    await seed(under, 'expense', 200, IN_TODAY);
    const p = await position(under);
    expect(p.todaySpent).toBe(200);
    expect(p.targetDay).toBeCloseTo(14800 / DAYS);
    expect(p.remaining).toBeCloseTo(14800 / DAYS - 200);
    expect(p.over).toBe(false);

    const over = await newChat();
    await seed(over, 'income', 1000, IN_PERIOD);
    await seed(over, 'expense', 200, IN_TODAY);
    const q = await position(over);
    expect(q.targetDay).toBeCloseTo(800 / DAYS);
    expect(q.over).toBe(true);
    expect(q.remaining).toBeCloseTo(800 / DAYS - 200);
  });

  it('money from the previous cycle carries over', async () => {
    const c = await newChat();
    await seed(c, 'income', 10000, PREV_CYCLE);
    expect((await spend(c, 0)).targetDay).toBeCloseTo(10000 / DAYS);
  });

  it('the plan cap limits the target only when lower', async () => {
    const c = await newChat();
    await seed(c, 'income', 25000, IN_PERIOD); // 1000 a day
    expect((await spend(c, 0, 300)).targetDay).toBeCloseTo(300);
    expect((await spend(c, 0, 5000)).targetDay).toBeCloseTo(1000);
  });
});
