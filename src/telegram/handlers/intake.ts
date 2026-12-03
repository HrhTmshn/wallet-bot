// Free text, voice and receipts: the AI recognises transactions, the bot shows a
// preview, and nothing is written until the user taps "confirm".
import type { CallbackQuery, InlineKeyboardMarkup, Message } from '@grammyjs/types';
import { AIRateLimited, AIProviderError } from '../../ai/errors.ts';
import type { ChatContext, Intent, ParsedTx } from '../../ai/schemas.ts';
import { dumpTxs, loadTxs } from '../../ai/schemas.ts';
import { esc, hideMoney } from '../../core/format.ts';
import { fixed2, pyLen, pyRepr, pySlice, pySum } from '../../core/num.ts';
import { msToUs, pyIsoformat, usToMs } from '../../core/pytime.ts';
import { parseIntPy, strip, stripEnd } from '../../core/text.ts';
import { type ConservationCheck, checkConservation, checkTodaySpend } from '../../domain/budget.ts';
import type { Category, Chat, TxKind, TxSource } from '../../domain/models.ts';
import * as categories from '../../storage/categories.ts';
import * as pending from '../../storage/pendingExtractions.ts';
import * as txRepo from '../../storage/transactions.ts';
import { answerCallback, button, type Ctx, editText, kb, type Keyboard, reply, safeEdit } from '../context.ts';

export const KIND_LABELS: Record<TxKind, string> = {
  income: '💰 Доход',
  expense: '💸 Расход',
  saving: '🐷 Накопление',
  withdrawal: '💵 Возврат',
};

export const MAX_INPUT_CHARS = 500;
const MAX_VOICE_SECONDS = 120;
const MAX_NEW_CATEGORY_CHARS = 30;
const MAX_RECEIPT_BYTES = 5_000_000;
const MAX_RECEIPT_PDF_BYTES = 10_000_000;
const RECEIPT_MAX_AGE_US = 31 * 86_400_000_000;
const DAY_US = 86_400_000_000;

export async function chatContext(ctx: Ctx): Promise<ChatContext> {
  const chat = ctx.chat;
  const [cats, learned] = await Promise.all([
    categories.listForChat(ctx.db, chat.id),
    txRepo.topNoteCategoryMappings(ctx.db, chat.id),
  ]);
  return {
    nowUs: msToUs(ctx.now),
    timezone: chat.timezone,
    currency: chat.currency,
    categories: cats.map((c) => ({ name: c.name, kind: c.kind })),
    learnedMappings: learned,
    notes: [],
  };
}

// ---------------------------------------------------------------- preview

function short(t: ParsedTx): string {
  const text = t.note || t.category_name;
  return pyLen(text) <= 20 ? text : pySlice(text, 18) + '…';
}

function blockMsg(check: ConservationCheck, currency: string, hide: boolean): string {
  if (check.violated === 'savings') {
    return `🚫 Не могу записать: в копилке только ${hideMoney(`${fixed2(check.savingsBase)} ${currency}`, hide)}.`;
  }
  return `🚫 Не могу записать: в кошельке только ${hideMoney(`${fixed2(check.walletBase)} ${currency}`, hide)}.`;
}

async function spendWarning(ctx: Ctx, items: ParsedTx[], hide: boolean): Promise<string | null> {
  const chat = ctx.chat;
  const daily = pySum(items.filter((t) => t.kind === 'expense' && !t.is_lump_sum).map((t) => t.amount));
  if (daily <= 0) return null;
  const check = await checkTodaySpend(ctx.db, chat.id, chat.timezone, chat.payDay, daily, ctx.now, chat.maxDailyPlan);
  if (!check.over) return null;
  const spent = hideMoney(`${fixed2(check.todaySpent)} ${chat.currency}`, hide);
  return (
    `⚠ Сегодня уже потрачено ${spent}. ` +
    `После операции будет ${hideMoney(fixed2(check.todayAfter), hide)}, ` +
    `таргет ${hideMoney(fixed2(check.targetDay), hide)}. Превышение: +${hideMoney(fixed2(check.by), hide)}.`
  );
}

function previewText(items: ParsedTx[], currency: string, confidence: number, warning: string | null, block: string | null, hide: boolean): string {
  const lines = ['Распознал, подтверди:\n'];
  let total = 0;
  for (const t of items) {
    const flags: string[] = [];
    if (t.is_new_category) flags.push('новая категория');
    if (t.kind === 'expense') flags.push(t.is_lump_sum ? 'разовая' : 'ежедневная');
    const marker = flags.length ? ` [${flags.join(', ')}]` : '';
    const note = t.note ? ` — ${esc(t.note)}` : '';
    lines.push(`${KIND_LABELS[t.kind]} · ${esc(t.category_name)}${marker} · ${hideMoney(`${fixed2(t.amount)} ${currency}`, hide)}${note}`);
    total += t.amount;
  }
  if (items.length > 1) lines.push(`\nИтого: ${hideMoney(`${fixed2(total)} ${currency}`, hide)}`);
  if (confidence < 0.7) lines.push(`\n⚠ Уверенность: ${Math.trunc(confidence * 100)}%`);
  if (warning) lines.push('', warning);
  if (block) lines.push('', block);
  return lines.join('\n');
}

function confirmKeyboard(items: ParsedTx[], pid: number, allowConfirm: boolean): InlineKeyboardMarkup {
  const rows: Keyboard = allowConfirm
    ? [[button('✅ Подтвердить', `txc:ok:${pid}`), button('❌ Отмена', `txc:no:${pid}`)]]
    : [[button('❌ Отмена', `txc:no:${pid}`)]];
  items.forEach((t, idx) => {
    if (t.kind === 'expense') {
      const label = t.is_lump_sum ? `🔁 «${short(t)}» → ежедневная` : `🔁 «${short(t)}» → разовая`;
      rows.push([button(label, `txc:lump:${pid}:${idx}`)]);
    }
    if (t.kind === 'withdrawal') return; // a savings withdrawal has a single category
    let label = `📂 «${short(t)}» → ${t.category_name}`;
    if (pyLen(label) > 60) label = pySlice(label, 58) + '…';
    rows.push([button(label, `txc:cat:${pid}:${idx}`)]);
  });
  return kb(rows);
}

// The preview always shows amounts in the clear: the user checks what was recognised.
async function previewView(ctx: Ctx, pid: number, items: ParsedTx[], confidence: number): Promise<[string, InlineKeyboardMarkup]> {
  const chat = ctx.chat;
  const warning = await spendWarning(ctx, items, false);
  const check = await checkConservation(ctx.db, chat.id, chat.timezone, chat.payDay, items.map((t) => [t.kind, t.amount]), ctx.now);
  const block = check.ok ? null : blockMsg(check, chat.currency, false);
  return [previewText(items, chat.currency, confidence, warning, block, false), confirmKeyboard(items, pid, check.ok)];
}

async function rerenderPreview(ctx: Ctx, cb: CallbackQuery, p: pending.PendingExtraction, items: ParsedTx[]): Promise<void> {
  const [text, markup] = await previewView(ctx, p.id, items, p.confidence);
  await safeEdit(ctx, cb, text, markup);
}

// ---------------------------------------------------------------- intake

function dropBadReceiptDate(t: ParsedTx, nowUs: number): ParsedTx {
  // Some tills print a wrong clock (2018 on a fresh receipt); such a date would
  // hide the purchase from the reports, so "now" is used instead.
  if (t.occurred_at === null) return t;
  if (nowUs - RECEIPT_MAX_AGE_US <= t.occurred_at && t.occurred_at <= nowUs + DAY_US) return t;
  console.warn(`receipt date ${pyIsoformat(t.occurred_at)} out of range, using now`);
  return { ...t, occurred_at: null };
}

async function matchCategoryKind(ctx: Ctx, t: ParsedTx): Promise<ParsedTx> {
  const existing = await categories.getByName(ctx.db, ctx.chat.id, t.category_name);
  if (!existing || existing.kind === t.kind) return t;
  const sameKind = await categories.listForChat(ctx.db, ctx.chat.id, t.kind);
  if (!sameKind.length) return t;
  const pick = sameKind.find((c) => c.name === 'Прочее') ?? sameKind[0]!;
  console.warn(`category ${JSON.stringify(existing.name)} is ${existing.kind}, tx is ${t.kind}: using ${JSON.stringify(pick.name)}`);
  return { ...t, category_name: pick.name, is_new_category: false };
}

async function processIntent(ctx: Ctx, msg: Message, result: Intent, rawText: string, source: TxSource, intro: string | null): Promise<void> {
  let valid = result.transactions.filter((t) => t.amount > 0);
  if (!valid.length) {
    if (result.clarification_needed) await reply(ctx, msg, result.clarification_needed);
    return;
  }
  if (source === 'receipt') valid = valid.map((t) => dropBadReceiptDate(t, msToUs(ctx.now)));
  const items: ParsedTx[] = [];
  for (const t of valid) items.push(await matchCategoryKind(ctx, t));

  const p = await pending.create(ctx.db, ctx.chat.id, rawText, dumpTxs(items), source, result.confidence, ctx.now);
  const [body, markup] = await previewView(ctx, p.id, items, result.confidence);
  const sent = await reply(ctx, msg, intro ? `${intro}\n\n${body}` : body, { reply_markup: markup, parse_mode: 'HTML' });
  await pending.setPreviewMsgId(ctx.db, p.id, sent.message_id);
}

export async function runIntake(ctx: Ctx, msg: Message, text: string, source: TxSource, intro: string | null = null): Promise<void> {
  const aiCtx = await chatContext(ctx);
  let result: Intent;
  try {
    result = await ctx.ai.extract(text, aiCtx);
  } catch (e) {
    if (e instanceof AIRateLimited) return void (await reply(ctx, msg, 'Сервис распознавания занят. Попробуй через минуту.'));
    if (!(e instanceof AIProviderError)) throw e;
    console.error(`AI provider failed for chat=${ctx.chat.id}: ${e.message}`);
    return void (await reply(ctx, msg, 'Не получилось разобрать. Попробуй переформулировать или /add.'));
  }
  await processIntent(ctx, msg, result, text, source, intro);
}

// Downloads a file the user sent; null after telling them it failed.
async function download(ctx: Ctx, msg: Message, fileId: string, what: string, failText: string): Promise<Uint8Array | null> {
  try {
    return await ctx.api.download(fileId);
  } catch (e) {
    console.error(`${what} download failed chat=${ctx.chat.id}: ${e}`);
    await reply(ctx, msg, failText);
    return null;
  }
}

export async function onVoice(ctx: Ctx, msg: Message, afterTranscript: (text: string) => Promise<boolean>): Promise<void> {
  const voice = msg.voice;
  if (!voice?.file_id) return;
  if (voice.duration && voice.duration > MAX_VOICE_SECONDS) {
    return void (await reply(
      ctx,
      msg,
      `Голосовое слишком длинное (${voice.duration}с, лимит ${MAX_VOICE_SECONDS}с). Запиши покороче.`,
    ));
  }
  const audio = await download(ctx, msg, voice.file_id, 'voice', 'Не получилось скачать голосовое. Попробуй ещё раз.');
  if (!audio) return;
  let transcript: string;
  try {
    transcript = await ctx.ai.transcribe(audio, 'audio/ogg');
  } catch (e) {
    if (e instanceof AIRateLimited) {
      return void (await reply(ctx, msg, 'Сервис распознавания занят. Попробуй через минуту или напиши текстом.'));
    }
    if (!(e instanceof AIProviderError)) throw e;
    console.error(`whisper failed chat=${ctx.chat.id}: ${e.message}`);
    return void (await reply(ctx, msg, 'Не получилось распознать голос. Попробуй текстом.'));
  }
  if (!transcript) return void (await reply(ctx, msg, 'Не расслышал. Попробуй ещё раз чётче или текстом.'));
  if (await afterTranscript(transcript)) return;
  await runIntake(ctx, msg, transcript, 'voice', `🎙 Распознал: «${esc(transcript)}»`);
}

async function receipt(ctx: Ctx, msg: Message, data: Uint8Array, mime: string, raw: string, intro: string, failText: string): Promise<void> {
  const aiCtx = await chatContext(ctx);
  let result: Intent;
  try {
    result = await ctx.ai.parseReceipt(data, mime, aiCtx);
  } catch (e) {
    if (e instanceof AIRateLimited) return void (await reply(ctx, msg, 'Сервис распознавания занят. Попробуй через минуту.'));
    if (!(e instanceof AIProviderError)) throw e;
    console.error(`receipt parser failed chat=${ctx.chat.id}: ${e.message}`);
    return void (await reply(ctx, msg, failText));
  }
  await processIntent(ctx, msg, result, raw, 'receipt', intro);
}

export async function onPhoto(ctx: Ctx, msg: Message): Promise<void> {
  const photo = msg.photo?.at(-1);
  if (!photo) return;
  if (photo.file_size && photo.file_size > MAX_RECEIPT_BYTES) {
    return void (await reply(
      ctx,
      msg,
      `Фото слишком тяжёлое (${Math.floor(photo.file_size / 1024)} KB, лимит ${Math.floor(MAX_RECEIPT_BYTES / 1024)} KB). Сожми или переснимь.`,
    ));
  }
  const image = await download(ctx, msg, photo.file_id, 'photo', 'Не получилось скачать фото. Попробуй ещё раз.');
  if (!image) return;
  await receipt(ctx, msg, image, 'image/jpeg', '[receipt photo]', '📸 Распознал чек:', 'Не получилось распознать чек. Переснимь при хорошем свете.');
}

export async function onPdf(ctx: Ctx, msg: Message): Promise<void> {
  const doc = msg.document;
  if (!doc?.file_id) return;
  if (doc.file_size && doc.file_size > MAX_RECEIPT_PDF_BYTES) {
    return void (await reply(
      ctx,
      msg,
      `PDF слишком тяжёлый (${Math.floor(doc.file_size / 1024)} KB, лимит ${Math.floor(MAX_RECEIPT_PDF_BYTES / 1024)} KB).`,
    ));
  }
  const pdf = await download(ctx, msg, doc.file_id, 'pdf', 'Не получилось скачать PDF. Попробуй ещё раз.');
  if (!pdf) return;
  await receipt(ctx, msg, pdf, 'application/pdf', '[receipt pdf]', '📄 Распознал PDF-чек:', 'Не получилось распознать PDF-чек.');
}

// ---------------------------------------------------------------- new category by reply

export async function handleCategoryReply(ctx: Ctx, msg: Message, text: string): Promise<boolean> {
  const target = msg.reply_to_message;
  if (!target) return false;
  const p = await pending.findByPreviewMsgId(ctx.db, ctx.chat.id, target.message_id);
  if (!p || p.awaitingNewCatForIdx === null) return false;
  await applyNewCategoryName(ctx, msg, p, text);
  return true;
}

async function applyNewCategoryName(ctx: Ctx, msg: Message, p: pending.PendingExtraction, raw: string): Promise<void> {
  const idx = p.awaitingNewCatForIdx!;
  const name = stripEnd(strip(raw), '.,;!?');
  if (!name || name.startsWith('/')) {
    return void (await reply(ctx, msg, 'Имя категории не может быть пустым или начинаться с /. Попробуй ещё раз.'));
  }
  if (pyLen(name) > MAX_NEW_CATEGORY_CHARS) {
    return void (await reply(ctx, msg, `Имя слишком длинное (макс ${MAX_NEW_CATEGORY_CHARS} симв.). Сократи.`));
  }
  const items = loadTxs(p.transactions);
  const item = items[idx];
  if (!item) return;
  const sameKind = await categories.listForChat(ctx.db, ctx.chat.id, item.kind);
  const existing = sameKind.find((c) => c.name.toLowerCase() === name.toLowerCase());
  items[idx] = existing
    ? { ...item, category_name: existing.name, is_new_category: false }
    : { ...item, category_name: name, is_new_category: true };
  await pending.updateTransactions(ctx.db, p.id, dumpTxs(items));
  await pending.setAwaitingNewCat(ctx.db, p.id, null);
  if (p.previewMsgId === null) return;
  const [text, markup] = await previewView(ctx, p.id, items, p.confidence);
  try {
    // no parse_mode here in the original bot either
    await editText(ctx, { chat: { id: msg.chat.id }, message_id: p.previewMsgId }, text, markup, false);
  } catch (e) {
    console.error(`edit preview after newcat reply failed: ${e}`);
  }
}

// ---------------------------------------------------------------- preview buttons

class BadCallback extends Error {}

// int() of each part after "txc:<action>:", with Python's split(":", n) limits.
function ints(data: string, count: number): number[] {
  const parts = data.split(':');
  const head = parts.slice(0, 2 + count - 1);
  const tail = parts.slice(2 + count - 1).join(':');
  const fields = [...head.slice(2), tail];
  if (parts.length < 2 + count) throw new BadCallback();
  return fields.map((f) => {
    const n = parseIntPy(f);
    if (n === null) throw new BadCallback();
    return n;
  });
}

async function ownedPending(ctx: Ctx, cb: CallbackQuery, pid: number): Promise<pending.PendingExtraction | null> {
  const p = await pending.getById(ctx.db, pid);
  if (!p || p.chatId !== ctx.chat.id) {
    await answerCallback(ctx, cb, 'Уже обработано');
    return null;
  }
  return p;
}

function pickerText(item: ParsedTx, hide: boolean): string {
  const label = esc(item.note || item.category_name);
  return `Выбери категорию для «${label}» (${KIND_LABELS[item.kind]} · ${hideMoney(fixed2(item.amount), hide)}):`;
}

function pickerKeyboard(pid: number, idx: number, item: ParsedTx, cats: Category[]): InlineKeyboardMarkup {
  const rows: Keyboard = [];
  let row: Keyboard[number] = [];
  for (const c of cats) {
    const marker = c.name === item.category_name && !item.is_new_category ? '✓ ' : '';
    row.push(button(`${marker}${c.name}`, `txc:catpick:${pid}:${idx}:${c.id}`));
    if (row.length === 2) {
      rows.push(row);
      row = [];
    }
  }
  if (row.length) rows.push(row);
  rows.push([button('✏ Создать новую', `txc:catnew:${pid}:${idx}`)]);
  rows.push([button('← Назад', `txc:catback:${pid}`)]);
  return kb(rows);
}

// byName: the chat's categories, kept up to date as new ones are made.
async function getOrCreateCategory(ctx: Ctx, byName: Map<string, Category>, t: ParsedTx): Promise<Category> {
  const existing = byName.get(t.category_name);
  if (existing) {
    if (existing.kind !== t.kind) console.warn(`category kind mismatch: db=${existing.kind} ai=${t.kind}, using db's`);
    if (existing.isArchived) {
      await categories.setArchived(ctx.db, existing.id, false);
      existing.isArchived = false;
    }
    return existing;
  }
  const created = await categories.create(ctx.db, ctx.chat.id, t.category_name, t.kind, ctx.now);
  byName.set(created.name, created);
  return created;
}

async function onLump(ctx: Ctx, cb: CallbackQuery): Promise<void> {
  const [pid, idx] = ints(cb.data!, 2) as [number, number];
  const p = await ownedPending(ctx, cb, pid);
  if (!p) return;
  const items = loadTxs(p.transactions);
  const item = items[idx];
  if (idx < 0 || !item) return answerCallback(ctx, cb, 'out of range', true);
  items[idx] = { ...item, is_lump_sum: !item.is_lump_sum };
  await pending.updateTransactions(ctx.db, pid, dumpTxs(items));
  await rerenderPreview(ctx, cb, p, items);
  await answerCallback(ctx, cb, 'Тип переключён');
}

async function onShowPicker(ctx: Ctx, cb: CallbackQuery): Promise<void> {
  const [pid, idx] = ints(cb.data!, 2) as [number, number];
  const p = await ownedPending(ctx, cb, pid);
  if (!p) return;
  if (p.awaitingNewCatForIdx !== null) await pending.setAwaitingNewCat(ctx.db, pid, null);
  const item = loadTxs(p.transactions)[idx];
  if (idx < 0 || !item) return answerCallback(ctx, cb, 'out of range', true);
  const cats = await categories.listForChat(ctx.db, ctx.chat.id, item.kind);
  await safeEdit(ctx, cb, pickerText(item, ctx.chat.hideAmounts), pickerKeyboard(pid, idx, item, cats));
  await answerCallback(ctx, cb);
}

async function onPickExisting(ctx: Ctx, cb: CallbackQuery): Promise<void> {
  const [pid, idx, catId] = ints(cb.data!, 3) as [number, number, number];
  const p = await ownedPending(ctx, cb, pid);
  if (!p) return;
  const cat = await categories.getById(ctx.db, catId);
  if (!cat || cat.chatId !== ctx.chat.id) return answerCallback(ctx, cb, 'Категория не найдена', true);
  const items = loadTxs(p.transactions);
  const item = items[idx];
  if (idx < 0 || !item) return answerCallback(ctx, cb, 'out of range', true);
  items[idx] = { ...item, category_name: cat.name, is_new_category: false };
  await pending.updateTransactions(ctx.db, pid, dumpTxs(items));
  await pending.setAwaitingNewCat(ctx.db, pid, null);
  await rerenderPreview(ctx, cb, p, items);
  await answerCallback(ctx, cb, 'Категория обновлена');
}

async function onStartNewCategory(ctx: Ctx, cb: CallbackQuery): Promise<void> {
  const [pid, idx] = ints(cb.data!, 2) as [number, number];
  const p = await ownedPending(ctx, cb, pid);
  if (!p) return;
  const item = loadTxs(p.transactions)[idx];
  if (idx < 0 || !item) return answerCallback(ctx, cb, 'out of range', true);
  await pending.setAwaitingNewCat(ctx.db, pid, idx);
  const text =
    `Ответь на это сообщение названием новой категории для «${esc(item.note || item.category_name)}» ` +
    `(до ${MAX_NEW_CATEGORY_CHARS} симв.).\n\n` +
    'Или ← Назад чтобы вернуться к превью.';
  await safeEdit(ctx, cb, text, kb([[button('← Назад', `txc:catback:${pid}`)]]));
  await answerCallback(ctx, cb);
}

async function onPickerBack(ctx: Ctx, cb: CallbackQuery): Promise<void> {
  const [pid] = ints(cb.data!, 1) as [number];
  const p = await ownedPending(ctx, cb, pid);
  if (!p) return;
  if (p.awaitingNewCatForIdx !== null) await pending.setAwaitingNewCat(ctx.db, pid, null);
  await rerenderPreview(ctx, cb, p, loadTxs(p.transactions));
  await answerCallback(ctx, cb);
}

async function onConfirm(ctx: Ctx, cb: CallbackQuery): Promise<void> {
  const [pid] = ints(cb.data!, 1) as [number];
  const p = await ownedPending(ctx, cb, pid);
  if (!p) return;
  if (!(await pending.remove(ctx.db, pid))) return answerCallback(ctx, cb, 'Уже обработано');
  const chat: Chat = ctx.chat;
  const items = loadTxs(p.transactions);

  // The balance may have changed since the preview (another preview confirmed first).
  const check = await checkConservation(ctx.db, chat.id, chat.timezone, chat.payDay, items.map((t) => [t.kind, t.amount]), ctx.now);
  if (!check.ok) {
    // The Python bot crashed right here (a missing argument): the preview stayed and a
    // second tap said «Уже обработано». Kept the same for now.
    throw new Error(`insufficient funds on confirm, pending ${pid}`);
  }

  const addedBy = cb.from.id;
  const byName = await categories.byNameForChat(ctx.db, chat.id);
  const cats: Category[] = [];
  for (const t of items) cats.push(await getOrCreateCategory(ctx, byName, t));
  // A receipt can have a dozen items: all inserts go as one batch.
  const ids = await txRepo.createMany(
    ctx.db,
    items.map((t, i) => ({
      chatId: chat.id,
      categoryId: cats[i]!.id,
      amount: t.amount,
      kind: t.kind,
      source: p.source,
      occurredAt: t.occurred_at === null ? undefined : usToMs(t.occurred_at),
      rawInput: p.rawText,
      addedByTgUserId: addedBy,
      isLumpSum: t.is_lump_sum,
      note: t.note,
    })),
    ctx.now,
  );
  const saved: [TxKind, number, string, boolean, string | null][] = [];
  items.forEach((t, i) => {
    const cat = cats[i]!;
    saved.push([t.kind, t.amount, cat.name, t.is_lump_sum, t.note]);
    console.log(
      `ai-tx created id=${ids[i]} chat_db_id=${chat.id} kind=${t.kind} amount=${pyRepr(t.amount)} category=${cat.name} ` +
        `source=${p.source} lump=${t.is_lump_sum ? 'True' : 'False'}`,
    );
  });
  if (!saved.length) {
    if (cb.message) await editText(ctx, cb.message, 'Ничего не сохранено.', null);
    return answerCallback(ctx, cb);
  }
  const summary = saved
    .map(
      ([k, amt, name, lump, note]) =>
        `${KIND_LABELS[k]} · ${esc(name)}${lump ? ' [разовая]' : ''} · ` +
        `${hideMoney(`${fixed2(amt)} ${chat.currency}`, chat.hideAmounts)}${note ? ' — ' + esc(note) : ''}`,
    )
    .join('\n');
  if (cb.message) await editText(ctx, cb.message, `✅ Записано ${saved.length}:\n\n${summary}`, null, true);
  await answerCallback(ctx, cb, 'Записано');
}

async function onCancel(ctx: Ctx, cb: CallbackQuery): Promise<void> {
  const [pid] = ints(cb.data!, 1) as [number];
  const p = await pending.getById(ctx.db, pid);
  if (p && p.chatId === ctx.chat.id) await pending.remove(ctx.db, pid);
  await safeEdit(ctx, cb, 'Отменено. Если я распознал неверно — попробуй переформулировать или /add вручную.', null, false);
  await answerCallback(ctx, cb, 'Отменено');
}

const ACTIONS: [string, (ctx: Ctx, cb: CallbackQuery) => Promise<void>][] = [
  ['txc:lump:', onLump],
  ['txc:cat:', onShowPicker],
  ['txc:catpick:', onPickExisting],
  ['txc:catnew:', onStartNewCategory],
  ['txc:catback:', onPickerBack],
  ['txc:ok:', onConfirm],
  ['txc:no:', onCancel],
];

export async function onPreviewCallback(ctx: Ctx, cb: CallbackQuery): Promise<boolean> {
  const data = cb.data;
  if (typeof data !== 'string') return false;
  const action = ACTIONS.find(([prefix]) => data.startsWith(prefix));
  if (!action) return false;
  try {
    await action[1](ctx, cb);
  } catch (e) {
    if (!(e instanceof BadCallback)) throw e;
    await answerCallback(ctx, cb, 'bad callback', true);
  }
  return true;
}
