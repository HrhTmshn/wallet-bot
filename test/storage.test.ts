// Repositories against a real local D1: isolation by chat, cascades, edits.
import { env } from 'cloudflare:test';
import { describe, expect, it } from 'vitest';
import { buildUserPrompt } from '../src/ai/prompts.ts';
import type { ChatContext } from '../src/ai/schemas.ts';
import type { TxKind } from '../src/domain/models.ts';
import * as categories from '../src/storage/categories.ts';
import * as chats from '../src/storage/chats.ts';
import * as pending from '../src/storage/pendingExtractions.ts';
import * as edits from '../src/storage/pendingTxEdits.ts';
import * as txRepo from '../src/storage/transactions.ts';
import * as users from '../src/storage/users.ts';

const db = env.DB;
const T = (iso: string) => Date.parse(iso);
const NOW = T('2026-06-03T12:00:00Z');

let nextTgId = 8000;
async function newChat(): Promise<{ id: number; tgId: number }> {
  const tgId = nextTgId++;
  await chats.createPending(db, tgId, 'private', 'Test', NOW);
  const chat = (await chats.setStatus(db, tgId, 'active', NOW))!;
  return { id: chat.id, tgId };
}

async function cat(chatId: number, name = 'Еда', kind: TxKind = 'expense') {
  return (await categories.getByName(db, chatId, name)) ?? categories.create(db, chatId, name, kind, NOW);
}

async function tx(chatId: number, opts: { amount?: number; note?: string | null; cat?: string; kind?: TxKind; at?: number; lump?: boolean } = {}) {
  const kind = opts.kind ?? 'expense';
  const c = await cat(chatId, opts.cat ?? 'Еда', kind);
  return txRepo.create(
    db,
    { chatId, categoryId: c.id, amount: opts.amount ?? 100, kind, source: 'text', note: opts.note ?? null, occurredAt: opts.at, isLumpSum: opts.lump },
    NOW,
  );
}

const count = async (sql: string, ...params: unknown[]) =>
  (await db.prepare(sql).bind(...params).first<{ n: number }>())!.n;

describe('chats and users', () => {
  it('a user keeps the first-seen time when updated', async () => {
    await users.upsert(db, 90001, 'old', 'A', null, T('2026-01-01T00:00:00Z'));
    await users.upsert(db, 90001, 'new', 'B', 'C', T('2026-02-01T00:00:00Z'));
    expect(await users.get(db, 90001)).toEqual({ telegramUserId: 90001, username: 'new', firstName: 'B', lastName: 'C' });
    const row = await db.prepare('SELECT first_seen_at FROM telegram_users WHERE telegram_user_id = 90001').first<{ first_seen_at: string }>();
    expect(row!.first_seen_at).toBe('2026-01-01T00:00:00+00:00');
  });

  it('approval time is stamped on activation and kept on block', async () => {
    const tgId = nextTgId++;
    const created = await chats.createPending(db, tgId, 'group', 'G', NOW);
    expect(created).toMatchObject({ status: 'pending', approvedAt: null });
    const active = await chats.setStatus(db, tgId, 'active', T('2026-06-04T00:00:00Z'));
    expect(active!.approvedAt).toBe('2026-06-04T00:00:00+00:00');
    const blocked = await chats.setStatus(db, tgId, 'blocked', T('2026-06-05T00:00:00Z'));
    expect(blocked).toMatchObject({ status: 'blocked', approvedAt: '2026-06-04T00:00:00+00:00' });
    expect(await chats.setStatus(db, 999999999, 'active', NOW)).toBeNull();
  });

  it('the admin chat is created active once and restored if blocked', async () => {
    const tgId = nextTgId++;
    const first = await chats.ensureAdminChat(db, tgId, 'Admin', NOW);
    expect(first.status).toBe('active');
    expect((await chats.ensureAdminChat(db, tgId, 'Admin', NOW)).id).toBe(first.id);
    await chats.setStatus(db, tgId, 'blocked', NOW);
    expect((await chats.ensureAdminChat(db, tgId, 'Admin', NOW)).status).toBe('active');
  });

  it('forgetting a chat deletes all its data', async () => {
    const chat = await newChat();
    const t = await tx(chat.id);
    const p = await pending.create(db, chat.id, 'x', '[]', 'text', 0.9, NOW);
    await edits.create(db, { chatId: chat.id, promptMsgId: 5, transactionId: t.id, field: 'amount', cardMsgId: 4, listPage: 0, listSid: null }, NOW);
    expect(await chats.deleteByTgId(db, chat.tgId)).toBe(true);
    expect(await chats.deleteByTgId(db, chat.tgId)).toBe(false);
    expect(await count('SELECT COUNT(*) AS n FROM transactions WHERE chat_id = ?', chat.id)).toBe(0);
    expect(await count('SELECT COUNT(*) AS n FROM categories WHERE chat_id = ?', chat.id)).toBe(0);
    expect(await pending.getById(db, p.id)).toBeNull();
    expect(await edits.getByPromptMsg(db, chat.id, 5)).toBeNull();
  });
});

describe('categories', () => {
  it('names are unique per chat, not across chats', async () => {
    const a = await newChat();
    const b = await newChat();
    await categories.create(db, a.id, 'Еда', 'expense', NOW);
    await expect(categories.create(db, a.id, 'Еда', 'expense', NOW)).rejects.toThrow();
    await expect(categories.create(db, b.id, 'Еда', 'expense', NOW)).resolves.toBeTruthy();
  });

  it('default categories are seeded once', async () => {
    const chat = await newChat();
    const first = await categories.seedForChat(db, chat.id, NOW);
    expect(first).toBeGreaterThan(10);
    expect(await categories.seedForChat(db, chat.id, NOW)).toBe(0);
    expect((await categories.listForChat(db, chat.id)).length).toBe(first);
  });
});

describe('pending previews', () => {
  it('create, update, find by preview message, delete once', async () => {
    const chat = await newChat();
    const p = await pending.create(db, chat.id, 'кофе 85', '[{"a":1}]', 'text', 0.8, NOW);
    expect(p).toMatchObject({ chatId: chat.id, previewMsgId: null, rawText: 'кофе 85', awaitingNewCatForIdx: null });
    await pending.setPreviewMsgId(db, p.id, 77);
    await pending.updateTransactions(db, p.id, '[{"a":2}]');
    await pending.setAwaitingNewCat(db, p.id, 1);
    expect(await pending.getById(db, p.id)).toMatchObject({ previewMsgId: 77, transactions: '[{"a":2}]', awaitingNewCatForIdx: 1 });
    expect((await pending.findByPreviewMsgId(db, chat.id, 77))!.id).toBe(p.id);
    expect(await pending.remove(db, p.id)).toBe(true);
    expect(await pending.remove(db, p.id)).toBe(false);
    expect(await pending.getById(db, 123456789)).toBeNull();
  });

  it('two previews live side by side; lookups stay inside the chat', async () => {
    const a = await newChat();
    const b = await newChat();
    const p1 = await pending.create(db, a.id, '1', '[]', 'text', 1, NOW);
    const p2 = await pending.create(db, a.id, '2', '[]', 'voice', 1, NOW);
    await pending.setPreviewMsgId(db, p1.id, 10);
    await pending.setPreviewMsgId(db, p2.id, 11);
    expect((await pending.findByPreviewMsgId(db, a.id, 10))!.id).toBe(p1.id);
    expect((await pending.findByPreviewMsgId(db, a.id, 11))!.id).toBe(p2.id);
    expect(await pending.findByPreviewMsgId(db, b.id, 10)).toBeNull();
  });
});

describe('pending transaction edits', () => {
  it('a new prompt on the same message replaces the old one; chats are isolated', async () => {
    const a = await newChat();
    const b = await newChat();
    const t = await tx(a.id);
    const base = { chatId: a.id, promptMsgId: 50, transactionId: t.id, cardMsgId: 49, listPage: 0, listSid: null };
    await edits.create(db, { ...base, field: 'amount' }, NOW);
    await edits.create(db, { ...base, field: 'note', listPage: 2, listSid: 'abc' }, NOW);
    expect(await edits.getByPromptMsg(db, a.id, 50)).toMatchObject({ field: 'note', listPage: 2, listSid: 'abc' });
    expect(await edits.getByPromptMsg(db, b.id, 50)).toBeNull();
    await edits.remove(db, a.id, 50);
    expect(await edits.getByPromptMsg(db, a.id, 50)).toBeNull();
  });

  it('deleting the transaction drops its pending edit', async () => {
    const chat = await newChat();
    const t = await tx(chat.id);
    await edits.create(db, { chatId: chat.id, promptMsgId: 60, transactionId: t.id, field: 'amount', cardMsgId: 59, listPage: 0, listSid: null }, NOW);
    await txRepo.remove(db, t.id, chat.id);
    expect(await edits.getByPromptMsg(db, chat.id, 60)).toBeNull();
  });
});

describe('transaction edits', () => {
  it('lists newest first with paging, per chat', async () => {
    const a = await newChat();
    const b = await newChat();
    const ids = [];
    for (let i = 0; i < 5; i++) ids.push((await tx(a.id, { at: T(`2026-06-0${i + 1}T10:00:00Z`) })).id);
    await tx(b.id);
    expect((await txRepo.listRecent(db, a.id, 10)).map((t) => t.id)).toEqual([...ids].reverse());
    expect((await txRepo.listRecent(db, a.id, 2, 2)).map((t) => t.id)).toEqual([ids[2], ids[1]]);
    expect(await txRepo.countForChat(db, a.id)).toBe(5);
    expect(await txRepo.countForChat(db, b.id)).toBe(1);
  });

  it('every update is limited to its own chat', async () => {
    const a = await newChat();
    const b = await newChat();
    const t = await tx(a.id, { amount: 10, note: 'хлеб' });
    expect(await txRepo.updateAmount(db, t.id, b.id, 999)).toBe(false);
    expect(await txRepo.remove(db, t.id, b.id)).toBe(false);
    expect((await txRepo.getById(db, t.id))!.amount).toBe(10);

    expect(await txRepo.updateAmount(db, t.id, a.id, 12.5)).toBe(true);
    await txRepo.updateNote(db, t.id, a.id, 'батон');
    expect(await txRepo.getById(db, t.id)).toMatchObject({ amount: 12.5, note: 'батон' });
    await txRepo.updateNote(db, t.id, a.id, null);
    expect((await txRepo.getById(db, t.id))!.note).toBeNull();
    await txRepo.updateOccurredAt(db, t.id, a.id, T('2026-05-01T08:30:00Z'));
    expect((await txRepo.getById(db, t.id))!.occurredAt).toBe(T('2026-05-01T08:30:00Z'));
    expect(await db.prepare('SELECT occurred_at AS v FROM transactions WHERE id = ?').bind(t.id).first('v')).toBe('2026-05-01T08:30:00+00:00');
    const other = await cat(a.id, 'Кафе');
    await txRepo.updateCategory(db, t.id, a.id, other.id);
    expect((await txRepo.getById(db, t.id))!.categoryId).toBe(other.id);
    expect(await txRepo.remove(db, t.id, a.id)).toBe(true);
    expect(await txRepo.remove(db, t.id, a.id)).toBe(false);
  });

  it('changing the kind keeps or resets the lump-sum flag', async () => {
    const chat = await newChat();
    const t = await tx(chat.id, { lump: true });
    await txRepo.updateKind(db, t.id, chat.id, 'saving', false);
    expect(await txRepo.getById(db, t.id)).toMatchObject({ kind: 'saving', isLumpSum: true });
    await txRepo.updateKind(db, t.id, chat.id, 'expense', true);
    expect(await txRepo.getById(db, t.id)).toMatchObject({ kind: 'expense', isLumpSum: false });
    await txRepo.updateIsLumpSum(db, t.id, chat.id, true);
    expect((await txRepo.getById(db, t.id))!.isLumpSum).toBe(true);
  });

  it('lump sums count only in their own sums', async () => {
    const chat = await newChat();
    const day = [T('2026-06-03T00:00:00Z'), T('2026-06-04T00:00:00Z')] as const;
    await tx(chat.id, { amount: 300, lump: true, at: T('2026-06-03T09:00:00Z') });
    await tx(chat.id, { amount: 40, at: T('2026-06-03T10:00:00Z') });
    await tx(chat.id, { amount: 1000, kind: 'income', cat: 'Зарплата', lump: true, at: T('2026-06-03T11:00:00Z') });
    expect(await txRepo.sumLumpInPeriod(db, chat.id, ...day)).toBe(300);
    expect(await txRepo.sumTodayNonLump(db, chat.id, ...day)).toBe(40);
  });
});

describe('learned "note → category" pairs', () => {
  it('empty without notes; skips empty notes', async () => {
    const chat = await newChat();
    expect(await txRepo.topNoteCategoryMappings(db, chat.id)).toEqual([]);
    for (const note of [null, '', '   ']) await tx(chat.id, { note });
    await tx(chat.id, { note: 'хлеб' });
    expect(await txRepo.topNoteCategoryMappings(db, chat.id)).toEqual([['хлеб', 'Еда']]);
  });

  it('the most used category wins; chats are separate', async () => {
    const a = await newChat();
    const b = await newChat();
    await tx(a.id, { note: 'стики', cat: 'Прочее' });
    for (let i = 0; i < 3; i++) await tx(a.id, { note: 'стики', cat: 'Сигареты' });
    await tx(a.id, { note: 'молоко' });
    await tx(b.id, { note: 'хлеб' });
    expect(Object.fromEntries(await txRepo.topNoteCategoryMappings(db, a.id))).toEqual({ стики: 'Сигареты', молоко: 'Еда' });
    expect(await txRepo.topNoteCategoryMappings(db, b.id)).toEqual([['хлеб', 'Еда']]);
  });

  it('respects the limit', async () => {
    const chat = await newChat();
    const food = await cat(chat.id);
    const insert = db.prepare(
      `INSERT INTO transactions (chat_id, category_id, amount, kind, occurred_at, source, created_at, note)
       VALUES (?, ?, 1, 'expense', '2026-06-03T12:00:00+00:00', 'text', '2026-06-03T12:00:00+00:00', ?)`,
    );
    await db.batch(Array.from({ length: 50 }, (_, i) => insert.bind(chat.id, food.id, `item-${i}`)));
    expect((await txRepo.topNoteCategoryMappings(db, chat.id, 10)).length).toBe(10);
    expect((await txRepo.topNoteCategoryMappings(db, chat.id, 30)).length).toBe(30);
  });

  it('the AI prompt shows the pairs only when there are any', () => {
    const ctx: ChatContext = { nowUs: NOW * 1000, timezone: 'Europe/Kyiv', currency: 'UAH', categories: [{ name: 'Еда', kind: 'expense' }], learnedMappings: [], notes: [] };
    const withPairs = buildUserPrompt('купил стики 120', { ...ctx, learnedMappings: [['стики', 'Сигареты'], ['хитсы', 'Сигареты']] });
    expect(withPairs).toContain('История соответствий');
    expect(withPairs).toContain('"стики"');
    expect(withPairs).toContain('"хитсы"');
    const without = buildUserPrompt('купил молоко 76', ctx);
    expect(without).not.toContain('История соответствий');
    expect(without).toContain('Сообщение: купил молоко 76');
  });
});

describe('/find filters', () => {
  const BASE = T('2026-06-10T12:00:00Z');
  const DAY_MS = 86_400_000;
  const none: txRepo.TxFilter = { noteKeywords: [], amountMin: null, amountMax: null, dateStart: null, dateEnd: null, categoryName: null, kind: null };

  async function seeded() {
    const chat = await newChat();
    await tx(chat.id, { amount: 40, note: 'хлеб', at: BASE });
    await tx(chat.id, { amount: 200, note: 'Мясо куриное', at: BASE - 5 * DAY_MS });
    await tx(chat.id, { amount: 90, note: 'Lucky Strike', cat: 'Сигареты', at: BASE - DAY_MS });
    await tx(chat.id, { amount: 95, note: 'стики', cat: 'Сигареты', at: BASE - 20 * DAY_MS });
    await tx(chat.id, { amount: 25000, note: 'зп', cat: 'Зарплата', kind: 'income', at: BASE });
    const notes = async (f: Partial<txRepo.TxFilter>) => new Set((await txRepo.listByFilters(db, chat.id, { ...none, ...f }, 10)).map((t) => t.note));
    const n = (f: Partial<txRepo.TxFilter>) => txRepo.countByFilters(db, chat.id, { ...none, ...f });
    return { chat, notes, n };
  }

  it('note keywords ignore case, Cyrillic too, and are OR-ed', async () => {
    const { notes } = await seeded();
    expect(await notes({ noteKeywords: ['мясо'] })).toEqual(new Set(['Мясо куриное']));
    expect(await notes({ noteKeywords: ['МЯСО'] })).toEqual(new Set(['Мясо куриное']));
    expect(await notes({ noteKeywords: ['стики', 'Lucky'] })).toEqual(new Set(['стики', 'Lucky Strike']));
    // OR among keywords, AND with the category
    expect(await notes({ noteKeywords: ['стики', 'хлеб'], categoryName: 'Сигареты' })).toEqual(new Set(['стики']));
  });

  it('keywords work like SQLite LIKE: _ is one character, % any run', async () => {
    const { notes } = await seeded();
    expect(await notes({ noteKeywords: ['х_еб'] })).toEqual(new Set(['хлеб']));
    expect(await notes({ noteKeywords: ['мясо%ное'] })).toEqual(new Set(['Мясо куриное']));
    expect(await notes({ noteKeywords: ['(.*)'] })).toEqual(new Set());
  });

  it('amount, category, kind and date filters', async () => {
    const { notes, n } = await seeded();
    expect(await notes({ amountMax: 95 })).toEqual(new Set(['хлеб', 'Lucky Strike', 'стики']));
    expect(await n({ amountMin: 200 })).toBe(2);
    expect(await notes({ amountMin: 90, amountMax: 90 })).toEqual(new Set(['Lucky Strike']));
    expect(await n({ categoryName: 'Сигареты' })).toBe(2);
    expect(await n({ categoryName: 'Несуществующая' })).toBe(0);
    expect(await notes({ kind: 'income' })).toEqual(new Set(['зп']));
    expect(await n({ dateStart: BASE - 2 * DAY_MS, dateEnd: BASE + 1000 })).toBe(3);
    expect(await notes({ categoryName: 'Сигареты', amountMax: 90 })).toEqual(new Set(['Lucky Strike']));
  });

  it('no filter returns everything, newest first, in pages', async () => {
    const { chat, n } = await seeded();
    expect(await n({})).toBe(5);
    const page0 = await txRepo.listByFilters(db, chat.id, none, 2, 0);
    const page1 = await txRepo.listByFilters(db, chat.id, none, 2, 2);
    expect(page0.map((t) => t.note)).toEqual(['зп', 'хлеб']);
    expect(page1.map((t) => t.note)).toEqual(['Lucky Strike', 'Мясо куриное']);
  });

  it('notes for the search AI and categories with transactions', async () => {
    const { chat } = await seeded();
    await cat(chat.id, 'Пустая');
    const pairs = Object.fromEntries(await txRepo.distinctNotes(db, chat.id, 40));
    expect(pairs).toMatchObject({ 'Мясо куриное': 'Еда', 'Lucky Strike': 'Сигареты' });
    expect(Object.keys(pairs).length).toBe(5);
    expect((await txRepo.distinctNotes(db, chat.id, 2)).length).toBe(2);
    expect((await categories.listNonempty(db, chat.id)).map((c) => c.name)).not.toContain('Пустая');
  });
});
