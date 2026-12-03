// /transactions: the paged list and the transaction card text.
import { ddmm, ddmmyyyy, toLocal } from '../core/clock.ts';
import { esc, hideMoney } from '../core/format.ts';
import { fixed2, pyLen, pySlice } from '../core/num.ts';
import { usToMs } from '../core/pytime.ts';
import { parseIntPy } from '../core/text.ts';
import type { Chat, Transaction, TxKind, TxSource } from '../domain/models.ts';
import * as categoryRepo from '../storage/categories.ts';
import * as searches from '../storage/searches.ts';
import * as txRepo from '../storage/transactions.ts';

export const PAGE_SIZE = 10;

export interface Button {
  text: string;
  callback_data: string;
}
export type Keyboard = Button[][];

const KIND_EMOJI: Record<TxKind, string> = { income: '💰', expense: '💸', saving: '💼', withdrawal: '💵' };
export const KIND_FULL: Record<TxKind, string> = {
  income: '💰 Доход',
  expense: '💸 Расход',
  saving: '💼 Накопление',
  withdrawal: '💵 Возврат',
};
const CURRENCY_SHORT: Record<string, string> = { UAH: '₴', USD: '$', EUR: '€' };
const WEEKDAY_RU = ['понедельник', 'вторник', 'среда', 'четверг', 'пятница', 'суббота', 'воскресенье'];
const SOURCE_LABEL: Record<TxSource, string> = {
  text: 'текстовое сообщение',
  voice: 'голосовое сообщение',
  receipt: 'фото чека',
  manual: 'вручную (/add)',
};

// List cursor: a page plus an optional search session id, packed into one
// callback_data slot as "3" (global list) or "3.<sid>" (search results).
export interface ListScope {
  page: number;
  sid: string | null;
}

// null where the original bot would fail to parse the page number.
export function parseScope(token: string): ListScope | null {
  const dot = token.indexOf('.');
  const page = parseIntPy(dot >= 0 ? token.slice(0, dot) : token);
  if (page === null) return null;
  return { page, sid: dot >= 0 ? token.slice(dot + 1) : null };
}

export function fmtScope(scope: ListScope): string {
  return scope.sid ? `${scope.page}.${scope.sid}` : String(scope.page);
}

const CLOSE: Button = { text: 'Закрыть', callback_data: 'txed:close' };

export async function renderListPage(db: D1Database, chat: Chat, page: number, sid: string | null = null): Promise<{ text: string; keyboard: Keyboard }> {
  if (sid) {
    const session = await searches.getSession(db, chat.id, sid);
    if (session) return renderFilteredPage(db, chat, session, page);
    // the search session expired: fall back to the global list
  }
  const total = await txRepo.countForChat(db, chat.id);
  if (total === 0) return { text: 'Транзакций пока нет.', keyboard: [[CLOSE]] };

  page = Math.max(0, page);
  let offset = page * PAGE_SIZE;
  if (offset >= total) {
    page = Math.max(0, Math.floor((total - 1) / PAGE_SIZE));
    offset = page * PAGE_SIZE;
  }

  const txs = await txRepo.listRecent(db, chat.id, PAGE_SIZE, offset);
  const keyboard = await rows(db, chat, txs, { page, sid: null });
  keyboard.push(nav(page, offset, total, null));
  return { text: `Транзакции ${offset + 1}–${offset + txs.length} из ${total}`, keyboard };
}

async function rows(db: D1Database, chat: Chat, txs: Transaction[], scope: ListScope): Promise<Keyboard> {
  const cats = await categoryRepo.namesById(db, txs.map((t) => t.categoryId));
  return txs.map((t) => [
    { text: renderRow(t, cats.get(t.categoryId) ?? null, chat), callback_data: `txed:open:${t.id}:${fmtScope(scope)}` },
  ]);
}

function nav(page: number, offset: number, total: number, sid: string | null): Button[] {
  const out: Button[] = [];
  if (page > 0) out.push({ text: 'Новее →', callback_data: `txed:list:${fmtScope({ page: page - 1, sid })}` });
  out.push(CLOSE);
  if (offset + PAGE_SIZE < total) out.push({ text: '← Старее', callback_data: `txed:list:${fmtScope({ page: page + 1, sid })}` });
  return out;
}

export function toTxFilter(f: searches.SearchFilter): txRepo.TxFilter {
  return {
    noteKeywords: f.noteKeywords,
    amountMin: f.amountMin,
    amountMax: f.amountMax,
    dateStart: f.dateStart === null ? null : usToMs(f.dateStart),
    dateEnd: f.dateEnd === null ? null : usToMs(f.dateEnd),
    categoryName: f.categoryName,
    kind: f.kind,
  };
}

async function renderFilteredPage(
  db: D1Database,
  chat: Chat,
  session: searches.SearchSession,
  page: number,
): Promise<{ text: string; keyboard: Keyboard }> {
  const filter = toTxFilter(session.filter);
  const total = await txRepo.countByFilters(db, chat.id, filter);
  if (total === 0) return { text: `${session.header}\n\nНичего не найдено.`, keyboard: [[CLOSE]] };

  page = Math.max(0, page);
  let offset = page * PAGE_SIZE;
  if (offset >= total) {
    page = Math.max(0, Math.floor((total - 1) / PAGE_SIZE));
    offset = page * PAGE_SIZE;
  }
  const txs = await txRepo.listByFilters(db, chat.id, filter, PAGE_SIZE, offset);
  const keyboard = await rows(db, chat, txs, { page, sid: session.sid });
  keyboard.push(nav(page, offset, total, session.sid));
  return { text: `${session.header}\n\nНайдено ${offset + 1}–${offset + txs.length} из ${total}`, keyboard };
}

export function renderRow(t: Transaction, catName: string | null, chat: Chat): string {
  const emoji = KIND_EMOJI[t.kind] ?? '·';
  const when = ddmm(toLocal(t.occurredAt, chat.timezone));
  const cat = catName || '???';
  const cur = CURRENCY_SHORT[chat.currency] ?? chat.currency;
  const base = chat.hideAmounts ? `${emoji} ${when} ${cat} •••` : `${emoji} ${when} ${cat} ${fmtAmount(t.amount)}${cur}`;
  if (t.note) {
    const room = Math.max(0, 50 - pyLen(base) - 3);
    if (room > 3) {
      const note = pyLen(t.note) <= room ? t.note : pySlice(t.note, room - 1) + '…';
      return `${base} · ${note}`;
    }
  }
  return base;
}

export function fmtAmount(amount: number): string {
  const r = pyRound(amount);
  return Math.abs(amount - r) < 0.005 ? String(r) : fixed2(amount);
}

// Python round(): half to even.
function pyRound(x: number): number {
  const r = Math.round(x);
  return Math.abs(x % 1) === 0.5 && r % 2 !== 0 ? r - 1 : r;
}

export async function renderCardText(db: D1Database, chat: Chat, tx: Transaction): Promise<string> {
  const cat = await categoryRepo.getById(db, tx.categoryId);
  const catName = cat ? cat.name : 'Категория удалена';
  const local = toLocal(tx.occurredAt, chat.timezone);
  const amount = hideMoney(`${fixed2(tx.amount)} ${chat.currency}`, chat.hideAmounts);
  const lines = [
    `${KIND_FULL[tx.kind]} · ${esc(catName)} · ${amount}`,
    `📅 ${ddmmyyyy(local)} (${WEEKDAY_RU[local.weekday]})`,
    tx.note ? `📝 ${esc(tx.note)}` : '📝 (нет описания)',
  ];
  if (tx.kind === 'expense') lines.push(`🏷 ${tx.isLumpSum ? 'разовая' : 'ежедневная'}`);
  lines.push('', `Источник: ${SOURCE_LABEL[tx.source] ?? tx.source}`);
  return lines.join('\n');
}
