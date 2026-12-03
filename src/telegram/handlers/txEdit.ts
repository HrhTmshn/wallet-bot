// /transactions: the list, the card and every edit made from it.
import type { CallbackQuery, InlineKeyboardMarkup, Message } from '@grammyjs/types';
import { ddmmyyyy, fromLocal, toIso, toLocal } from '../../core/clock.ts';
import { esc, hideMoney } from '../../core/format.ts';
import { fixed2, pyLen } from '../../core/num.ts';
import { parseFloatPy, parseIntPy, strip, stripEnd } from '../../core/text.ts';
import { checkConservation, maxEditableAmount } from '../../domain/budget.ts';
import type { Chat, Transaction, TxKind } from '../../domain/models.ts';
import { fmtScope, KIND_FULL, type ListScope, parseScope, renderCardText, renderListPage, renderRow } from '../../reports/txList.ts';
import * as categories from '../../storage/categories.ts';
import * as edits from '../../storage/pendingTxEdits.ts';
import * as txRepo from '../../storage/transactions.ts';
import { answer, answerCallback, button, type Ctx, editText, kb, type Keyboard, matchCommand, reply } from '../context.ts';
import { dataStartsWith, router } from '../router.ts';

const MAX_NOTE_CHARS = 200;
const MAX_CATEGORY_CHARS = 30;
const DATE_DELTAS = [0, -1, 1, -3, 3, -7, 7];
const DATE_LABELS: Record<number, string> = { 0: 'Сегодня', [-1]: '-1 дн', 1: '+1 дн', [-3]: '-3 дн', 3: '+3 дн', [-7]: '-7 дн', 7: '+7 дн' };

function logEdit(txId: number, chatId: number, field: string, oldValue: unknown, newValue: unknown): void {
  console.log(`tx edited id=${txId} chat_db_id=${chatId} ${field}: ${oldValue} -> ${newValue}`);
}

class BadData extends Error {}

function int(s: string | undefined): number {
  if (s === undefined) throw new BadData();
  const n = parseIntPy(s);
  if (n === null) throw new BadData();
  return n;
}

function scopeOf(token: string | undefined): ListScope {
  if (token === undefined) throw new BadData();
  const scope = parseScope(token);
  if (scope === null) throw new BadData();
  return scope;
}

function pairs(buttons: ReturnType<typeof button>[]): Keyboard {
  const rows: Keyboard = [];
  for (let i = 0; i < buttons.length; i += 2) rows.push(buttons.slice(i, i + 2));
  return rows;
}

const justBack = (scope: ListScope) => kb([[button('← К списку', `txed:list:${fmtScope(scope)}`)]]);

function cardKb(tx: Transaction, scope: ListScope): InlineKeyboardMarkup {
  const tok = fmtScope(scope);
  const kindRow = [button('🔄 Тип', `txed:m:k:${tx.id}:${tok}`)];
  if (tx.kind === 'expense') {
    kindRow.push(button(tx.isLumpSum ? '🔁 → ежедневная' : '🔁 → разовая', `txed:lump:${tx.id}:${tok}`));
  }
  return kb([
    [button('📅 Дата', `txed:m:date:${tx.id}:${tok}`), button('💰 Сумма', `txed:m:amt:${tx.id}:${tok}`)],
    [button('📂 Категория', `txed:m:cat:${tx.id}:${tok}`), button('📝 Note', `txed:m:note:${tx.id}:${tok}`)],
    kindRow,
    [button('🗑 Удалить', `txed:del:${tx.id}:${tok}`)],
    [button('← К списку', `txed:back:${tok}`)],
  ]);
}

function dateMenuKb(ctx: Ctx, tx: Transaction, scope: ListScope): InlineKeyboardMarkup {
  const tok = fmtScope(scope);
  const tz = ctx.chat.timezone;
  const today = ddmmyyyy(toLocal(ctx.now, tz));
  const txDay = ddmmyyyy(toLocal(tx.occurredAt, tz));
  const rows = pairs(
    DATE_DELTAS.map((d) => button(`${d === 0 && today === txDay ? '✓ ' : ''}${DATE_LABELS[d]}`, `txed:d:${tx.id}:${tok}:${d}`)),
  );
  rows.push([button('✏ Свой ввод (reply)', `txed:dcustom:${tx.id}:${tok}`)]);
  rows.push([button('← Назад', `txed:open:${tx.id}:${tok}`)]);
  return kb(rows);
}

function noteMenuKb(tx: Transaction, scope: ListScope): InlineKeyboardMarkup {
  const tok = fmtScope(scope);
  const rows: Keyboard = [[button('✏ Изменить (reply)', `txed:m:nset:${tx.id}:${tok}`)]];
  if (tx.note) rows.push([button('🗑 Очистить', `txed:nclr:${tx.id}:${tok}`)]);
  rows.push([button('← Назад', `txed:open:${tx.id}:${tok}`)]);
  return kb(rows);
}

async function categoryPickerKb(ctx: Ctx, tx: Transaction, scope: ListScope): Promise<InlineKeyboardMarkup> {
  const tok = fmtScope(scope);
  const cats = await categories.listForChat(ctx.db, tx.chatId, tx.kind);
  const rows = pairs(cats.map((c) => button(`${c.id === tx.categoryId ? '✓ ' : ''}${c.name}`, `txed:c:${tx.id}:${tok}:${c.id}`)));
  rows.push([button('✏ Создать новую', `txed:cnew:${tx.id}:${tok}`)]);
  rows.push([button('← Назад', `txed:open:${tx.id}:${tok}`)]);
  return kb(rows);
}

function kindMenuKb(tx: Transaction, scope: ListScope): InlineKeyboardMarkup {
  const tok = fmtScope(scope);
  const kinds: TxKind[] = ['expense', 'income', 'saving', 'withdrawal'];
  const rows = pairs(kinds.map((k) => button(`${k === tx.kind ? '✓ ' : ''}${KIND_FULL[k]}`, `txed:k:${tx.id}:${tok}:${k}`)));
  rows.push([button('← Назад', `txed:open:${tx.id}:${tok}`)]);
  return kb(rows);
}

// Edit in place; if that fails, send the same thing as a new message.
async function safeEdit(ctx: Ctx, cb: CallbackQuery, text: string, markup: InlineKeyboardMarkup | null): Promise<void> {
  const msg = cb.message;
  if (!msg) return;
  try {
    await editText(ctx, msg, text, markup, true);
  } catch {
    try {
      await ctx.api.sendMessage(msg.chat.id, text, { parse_mode: 'HTML', ...(markup ? { reply_markup: markup } : {}) });
    } catch (e) {
      console.error(`failed to render tx_edit message: ${e}`);
    }
  }
}

async function ownedTx(ctx: Ctx, id: number): Promise<Transaction | null> {
  const tx = await txRepo.getById(ctx.db, id);
  return tx && tx.chatId === ctx.chat.id ? tx : null;
}

async function gone(ctx: Ctx, cb: CallbackQuery, scope: ListScope): Promise<void> {
  await safeEdit(ctx, cb, 'Транзакция уже удалена.', justBack(scope));
  await answerCallback(ctx, cb);
}

export async function renderCard(ctx: Ctx, tx: Transaction, scope: ListScope): Promise<[string, InlineKeyboardMarkup]> {
  return [await renderCardText(ctx.db, ctx.chat, tx), cardKb(tx, scope)];
}

async function refreshCard(ctx: Ctx, cb: CallbackQuery, txId: number, scope: ListScope): Promise<void> {
  const tx = await ownedTx(ctx, txId);
  if (!tx) return safeEdit(ctx, cb, 'Транзакция уже удалена.', justBack(scope));
  const [text, markup] = await renderCard(ctx, tx, scope);
  await safeEdit(ctx, cb, text, markup);
}

async function listPage(ctx: Ctx, scope: ListScope): Promise<[string, InlineKeyboardMarkup]> {
  const page = await renderListPage(ctx.db, ctx.chat, scope.page, scope.sid);
  return [page.text, kb(page.keyboard)];
}

async function categoryName(ctx: Ctx, id: number): Promise<string | null> {
  return (await categories.getById(ctx.db, id))?.name ?? null;
}

async function requestReply(
  ctx: Ctx,
  cb: CallbackQuery,
  txId: number,
  scope: ListScope,
  field: edits.EditField,
  prompt: string,
): Promise<void> {
  const tx = await ownedTx(ctx, txId);
  if (!tx) return gone(ctx, cb, scope);
  if (!cb.message) return void (await answerCallback(ctx, cb));
  const msgId = cb.message.message_id;
  const back = kb([[button('← Назад', `txed:open:${tx.id}:${fmtScope(scope)}`)]]);
  const context = `Редактирую: ${esc(renderRow(tx, await categoryName(ctx, tx.categoryId), ctx.chat))}`;
  await safeEdit(ctx, cb, `${context}\n\n${prompt}`, back);
  await edits.create(
    ctx.db,
    {
      chatId: ctx.chat.id,
      promptMsgId: msgId,
      transactionId: tx.id,
      field,
      cardMsgId: msgId,
      listPage: scope.page,
      listSid: scope.sid,
    },
    ctx.now,
  );
  await answerCallback(ctx, cb);
}

async function balanceBase(ctx: Ctx, tx: Transaction): Promise<[number, number]> {
  const c = ctx.chat;
  const check = await checkConservation(ctx.db, c.id, c.timezone, c.payDay, [], ctx.now, [tx.kind, tx.amount]);
  return [check.walletBase, check.savingsBase];
}

async function onCallback(ctx: Ctx, cb: CallbackQuery, parts: string[]): Promise<void> {
  const action = parts[1]!;
  const chat = ctx.chat;
  switch (action) {
    case 'list':
    case 'back': {
      const [text, markup] = await listPage(ctx, scopeOf(parts[2]));
      await safeEdit(ctx, cb, text, markup);
      return void (await answerCallback(ctx, cb));
    }
    case 'open': {
      const txId = int(parts[2]);
      const scope = scopeOf(parts[3]);
      if (cb.message) await edits.remove(ctx.db, chat.id, cb.message.message_id);
      const tx = await ownedTx(ctx, txId);
      if (!tx) return gone(ctx, cb, scope);
      const [text, markup] = await renderCard(ctx, tx, scope);
      await safeEdit(ctx, cb, text, markup);
      return void (await answerCallback(ctx, cb));
    }
    case 'close':
      await safeEdit(ctx, cb, 'Закрыто.', null);
      return void (await answerCallback(ctx, cb));
    case 'm': {
      const sub = parts[2];
      const txId = int(parts[3]);
      const scope = scopeOf(parts[4]);
      if (sub === undefined) throw new BadData();
      const tx = await ownedTx(ctx, txId);
      if (!tx) return gone(ctx, cb, scope);
      const card = () => renderCardText(ctx.db, chat, tx);
      if (sub === 'date') await safeEdit(ctx, cb, await card(), dateMenuKb(ctx, tx, scope));
      else if (sub === 'amt') {
        const cap = maxEditableAmount(...(await balanceBase(ctx, tx)), tx.kind);
        const extra = cap === null ? '' : `, но не более ${hideMoney(`${fixed2(cap)} ${chat.currency}`, chat.hideAmounts)}`;
        return requestReply(ctx, cb, txId, scope, 'amount', `Ответь на это сообщение новой суммой (например 76 или 76.50${extra}).`);
      } else if (sub === 'note') await safeEdit(ctx, cb, await card(), noteMenuKb(tx, scope));
      else if (sub === 'nset') {
        return requestReply(ctx, cb, txId, scope, 'note', 'Ответь на это сообщение новым описанием (до 200 симв.).');
      } else if (sub === 'cat') await safeEdit(ctx, cb, await card(), await categoryPickerKb(ctx, tx, scope));
      else if (sub === 'k') await safeEdit(ctx, cb, await card(), kindMenuKb(tx, scope));
      return void (await answerCallback(ctx, cb));
    }
    case 'd': {
      const txId = int(parts[2]);
      const scope = scopeOf(parts[3]);
      const delta = int(parts[4]);
      const tx = await ownedTx(ctx, txId);
      if (!tx) return gone(ctx, cb, scope);
      const base = toLocal(delta === 0 ? ctx.now : tx.occurredAt, chat.timezone);
      const day = new Date(Date.UTC(base.year, base.month - 1, base.day + delta));
      const [y, m, d] = [day.getUTCFullYear(), day.getUTCMonth() + 1, day.getUTCDate()];
      const at = fromLocal(chat.timezone, y, m, d, 12);
      await txRepo.updateOccurredAt(ctx.db, tx.id, chat.id, at);
      logEdit(tx.id, chat.id, 'date', toIso(tx.occurredAt), toIso(at));
      await refreshCard(ctx, cb, tx.id, scope);
      return void (await answerCallback(ctx, cb, `Дата: ${ddmmyyyy(toLocal(at, chat.timezone))}`));
    }
    case 'dcustom':
      return requestReply(
        ctx,
        cb,
        int(parts[2]),
        scopeOf(parts[3]),
        'date',
        'Ответь на это сообщение датой в формате `DD.MM.YYYY` или `DD.MM` (тогда возьму текущий год).',
      );
    case 'c': {
      const txId = int(parts[2]);
      const scope = scopeOf(parts[3]);
      const catId = int(parts[4]);
      const tx = await ownedTx(ctx, txId);
      if (!tx) return gone(ctx, cb, scope);
      const cat = await categories.getById(ctx.db, catId);
      if (!cat || cat.chatId !== chat.id) return void (await answerCallback(ctx, cb, 'Категория не найдена', true));
      await txRepo.updateCategory(ctx.db, tx.id, chat.id, cat.id);
      logEdit(tx.id, chat.id, 'category_id', tx.categoryId, cat.id);
      await refreshCard(ctx, cb, tx.id, scope);
      return void (await answerCallback(ctx, cb, `Категория: ${cat.name}`));
    }
    case 'cnew':
      return requestReply(
        ctx,
        cb,
        int(parts[2]),
        scopeOf(parts[3]),
        'new_category',
        'Ответь на это сообщение названием новой категории (до 30 симв.).',
      );
    case 'nclr': {
      const txId = int(parts[2]);
      const scope = scopeOf(parts[3]);
      const tx = await ownedTx(ctx, txId);
      if (!tx) return gone(ctx, cb, scope);
      await txRepo.updateNote(ctx.db, tx.id, chat.id, null);
      await refreshCard(ctx, cb, tx.id, scope);
      return void (await answerCallback(ctx, cb, 'Note очищен'));
    }
    case 'k': {
      const txId = int(parts[2]);
      const scope = scopeOf(parts[3]);
      const newKind = parts[4];
      if (newKind === undefined) throw new BadData();
      if (!Object.hasOwn(KIND_FULL, newKind)) return void (await answerCallback(ctx, cb, 'Неизвестный тип', true));
      const kind = newKind as TxKind;
      const tx = await ownedTx(ctx, txId);
      if (!tx) return gone(ctx, cb, scope);
      const check = await checkConservation(ctx.db, chat.id, chat.timezone, chat.payDay, [[kind, tx.amount]], ctx.now, [
        tx.kind,
        tx.amount,
      ]);
      if (!check.ok) {
        const where = check.violated === 'savings' ? 'копилку' : 'кошелёк';
        return void (await answerCallback(ctx, cb, `Смена вида уведёт ${where} в минус — нельзя.`, true));
      }
      const resetLump = (tx.kind === 'expense') !== (kind === 'expense');
      await txRepo.updateKind(ctx.db, tx.id, chat.id, kind, resetLump);
      logEdit(tx.id, chat.id, 'kind', tx.kind, kind);
      await refreshCard(ctx, cb, tx.id, scope);
      return void (await answerCallback(ctx, cb, `Тип: ${KIND_FULL[kind]}`));
    }
    case 'lump': {
      const txId = int(parts[2]);
      const scope = scopeOf(parts[3]);
      const tx = await ownedTx(ctx, txId);
      if (!tx) return gone(ctx, cb, scope);
      if (tx.kind !== 'expense') {
        return void (await answerCallback(ctx, cb, 'Тип не expense — переключение разовая/ежедневная не имеет смысла', true));
      }
      await txRepo.updateIsLumpSum(ctx.db, tx.id, chat.id, !tx.isLumpSum);
      await refreshCard(ctx, cb, tx.id, scope);
      return void (await answerCallback(ctx, cb, 'Переключено'));
    }
    case 'del': {
      const txId = int(parts[2]);
      const scope = scopeOf(parts[3]);
      const tx = await ownedTx(ctx, txId);
      if (!tx) return gone(ctx, cb, scope);
      const tok = fmtScope(scope);
      const confirm = kb([
        [button('✓ Да, удалить', `txed:delok:${tx.id}:${tok}`), button('✗ Отмена', `txed:open:${tx.id}:${tok}`)],
      ]);
      await safeEdit(ctx, cb, 'Удалить эту транзакцию?\n\n' + (await renderCardText(ctx.db, chat, tx)), confirm);
      return void (await answerCallback(ctx, cb));
    }
    case 'delok': {
      const txId = int(parts[2]);
      const scope = scopeOf(parts[3]);
      if (await txRepo.remove(ctx.db, txId, chat.id)) console.log(`tx deleted id=${txId} chat_db_id=${chat.id}`);
      await safeEdit(ctx, cb, '🗑 Удалено.', justBack(scope));
      return void (await answerCallback(ctx, cb, 'Удалено'));
    }
    default:
      await answerCallback(ctx, cb);
  }
}

export const txEditRouter = router({
  messages: [
    async (ctx, msg) => {
      if (!(await matchCommand(ctx, msg, 'transactions'))) return false;
      const [text, markup] = await listPage(ctx, { page: 0, sid: null });
      await answer(ctx, msg, text, { reply_markup: markup, parse_mode: 'HTML' });
      return true;
    },
  ],
  callbacks: [
    async (ctx, cb) => {
      if (!dataStartsWith(cb, 'txed:')) return false;
      const parts = cb.data!.split(':');
      if (parts.length < 2) {
        await answerCallback(ctx, cb);
        return true;
      }
      try {
        await onCallback(ctx, cb, parts);
      } catch (e) {
        if (!(e instanceof BadData)) throw e;
        console.error(`malformed callback data: ${cb.data}`);
        await answerCallback(ctx, cb, 'Ошибка данных кнопки', true);
      }
      return true;
    },
  ],
});

// --- replies to the bot's "send me a new value" prompts ---------------------------

const DAY_RE = '(3[01]|[12][0-9]|0[1-9]|[1-9]| [1-9])';
const MONTH_RE = '(1[0-2]|0[1-9]|[1-9])';
const FULL_DATE = new RegExp(`^${DAY_RE}\\.${MONTH_RE}\\.([0-9]{4})$`);
const SHORT_DATE = new RegExp(`^${DAY_RE}\\.${MONTH_RE}$`);

function validDate(y: number, m: number, d: number): boolean {
  const leap = y % 4 === 0 && (y % 100 !== 0 || y % 400 === 0);
  const days = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1]!;
  return y >= 1 && d <= days;
}

// strptime with "%d.%m.%Y", then "%d.%m" (the year of "now"; Feb 29 is checked against 1900).
function parseDate(raw: string, nowYear: number): [number, number, number] | null {
  let m = FULL_DATE.exec(raw);
  if (m) {
    const [d, mo, y] = [Number(m[1]), Number(m[2]), Number(m[3])];
    if (validDate(y, mo, d)) return [y, mo, d];
  }
  m = SHORT_DATE.exec(raw);
  if (m) {
    const [d, mo] = [Number(m[1]), Number(m[2])];
    if (validDate(1900, mo, d)) return [nowYear, mo, d];
  }
  return null;
}

async function finalizeReply(ctx: Ctx, msg: Message, edit: edits.PendingTxEdit, confirmation: string): Promise<void> {
  const chat = ctx.chat;
  await edits.remove(ctx.db, chat.id, edit.promptMsgId);
  const scope: ListScope = { page: edit.listPage, sid: edit.listSid };
  const tx = await ownedTx(ctx, edit.transactionId);
  if (!tx) return;
  const [text, markup] = await renderCard(ctx, tx, scope);
  try {
    await editText(ctx, { chat: { id: msg.chat.id }, message_id: edit.cardMsgId }, text, markup, true);
    return;
  } catch {
    // the card is gone or unchanged: answer with a fresh one below
  }
  const fresh = await ownedTx(ctx, edit.transactionId);
  if (!fresh) return;
  const [text2, markup2] = await renderCard(ctx, fresh, scope);
  try {
    await reply(ctx, msg, `${confirmation}\n\n${text2}`, { reply_markup: markup2, parse_mode: 'HTML' });
  } catch (e) {
    console.error(`failed to render refreshed card after reply: ${e}`);
  }
}

async function applyAmount(ctx: Ctx, msg: Message, edit: edits.PendingTxEdit, text: string, tx: Transaction): Promise<void> {
  const chat = ctx.chat;
  const amount = parseFloatPy(strip(text).replace(/,/g, '.'));
  if (amount === null) return void (await reply(ctx, msg, 'Не похоже на число. Ответь, например, 76 или 76.50.'));
  if (amount <= 0) return void (await reply(ctx, msg, 'Сумма должна быть больше нуля.'));
  const check = await checkConservation(ctx.db, chat.id, chat.timezone, chat.payDay, [[tx.kind, amount]], ctx.now, [
    tx.kind,
    tx.amount,
  ]);
  if (!check.ok) {
    const cap = maxEditableAmount(check.walletBase, check.savingsBase, tx.kind);
    if (chat.hideAmounts || cap === null) return void (await reply(ctx, msg, 'Так нельзя — баланс уйдёт в минус.'));
    return void (await reply(
      ctx,
      msg,
      `Так нельзя — баланс уйдёт в минус. Введи не больше ${fixed2(cap)} ${chat.currency}.`,
    ));
  }
  await txRepo.updateAmount(ctx.db, edit.transactionId, chat.id, amount);
  logEdit(edit.transactionId, chat.id, 'amount', tx.amount, amount);
  const shown = hideMoney(`${fixed2(amount)} ${chat.currency}`, chat.hideAmounts);
  await finalizeReply(ctx, msg, edit, `✓ Сумма: ${shown}`);
}

async function applyNote(ctx: Ctx, msg: Message, edit: edits.PendingTxEdit, text: string): Promise<void> {
  const note = strip(text);
  if (!note) {
    return void (await reply(ctx, msg, 'Описание пустое — игнорирую. Используй «🗑 Очистить» если хочешь убрать.'));
  }
  if (pyLen(note) > MAX_NOTE_CHARS) {
    return void (await reply(ctx, msg, `Слишком длинно (макс ${MAX_NOTE_CHARS} симв.). Сократи.`));
  }
  await txRepo.updateNote(ctx.db, edit.transactionId, ctx.chat.id, note);
  await finalizeReply(ctx, msg, edit, `✓ Note: ${esc(note)}`);
}

async function applyDate(ctx: Ctx, msg: Message, edit: edits.PendingTxEdit, text: string): Promise<void> {
  const tz = ctx.chat.timezone;
  const parsed = parseDate(strip(text), toLocal(ctx.now, tz).year);
  if (!parsed) return void (await reply(ctx, msg, 'Не распознал. Ответь датой в формате `DD.MM.YYYY` или `DD.MM`.'));
  const [y, m, d] = parsed;
  const at = fromLocal(tz, y, m, d, 12);
  await txRepo.updateOccurredAt(ctx.db, edit.transactionId, ctx.chat.id, at);
  logEdit(edit.transactionId, ctx.chat.id, 'date', null, toIso(at));
  await finalizeReply(ctx, msg, edit, `✓ Дата: ${ddmmyyyy(toLocal(at, tz))}`);
}

async function applyNewCategory(ctx: Ctx, msg: Message, edit: edits.PendingTxEdit, text: string, kind: TxKind): Promise<void> {
  const chat = ctx.chat;
  const name = stripEnd(strip(text), '.,;!?');
  if (!name || name.startsWith('/')) return void (await reply(ctx, msg, 'Имя пустое или начинается с /. Попробуй ещё раз.'));
  if (pyLen(name) > MAX_CATEGORY_CHARS) {
    return void (await reply(ctx, msg, `Имя слишком длинное (макс ${MAX_CATEGORY_CHARS} симв.). Сократи.`));
  }
  const existing = await categories.getByName(ctx.db, chat.id, name);
  let cat;
  if (existing) {
    if (existing.kind !== kind) {
      return void (await reply(
        ctx,
        msg,
        `Категория «${existing.name}» уже есть, но для типа ${KIND_FULL[existing.kind]}. Переименуй или выбери другую.`,
      ));
    }
    if (existing.isArchived) await categories.setArchived(ctx.db, existing.id, false);
    cat = (await categories.getById(ctx.db, existing.id))!;
  } else {
    cat = await categories.create(ctx.db, chat.id, name, kind, ctx.now);
  }
  await txRepo.updateCategory(ctx.db, edit.transactionId, chat.id, cat.id);
  logEdit(edit.transactionId, chat.id, 'category_id', null, cat.id);
  await finalizeReply(ctx, msg, edit, `✓ Категория: ${esc(cat.name)}`);
}

// A reply to one of the prompts above; false if the message is something else.
export async function handleTxEditReply(ctx: Ctx, msg: Message, text: string): Promise<boolean> {
  const target = msg.reply_to_message;
  if (!target) return false;
  const chat: Chat = ctx.chat;
  const edit = await edits.getByPromptMsg(ctx.db, chat.id, target.message_id);
  if (!edit) return false;
  const tx = await ownedTx(ctx, edit.transactionId);
  if (!tx) {
    await edits.remove(ctx.db, chat.id, edit.promptMsgId);
    await reply(ctx, msg, 'Транзакция уже удалена.');
    return true;
  }
  if (edit.field === 'amount') await applyAmount(ctx, msg, edit, text, tx);
  else if (edit.field === 'note') await applyNote(ctx, msg, edit, text);
  else if (edit.field === 'date') await applyDate(ctx, msg, edit, text);
  else if (edit.field === 'new_category') await applyNewCategory(ctx, msg, edit, text, tx.kind);
  else await edits.remove(ctx.db, chat.id, edit.promptMsgId);
  return true;
}
