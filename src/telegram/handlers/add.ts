// /add: kind -> category -> amount -> confirm, step by step with buttons.
import type { InlineKeyboardMarkup } from '@grammyjs/types';
import { esc, hideMoney } from '../../core/format.ts';
import { fixed2 } from '../../core/num.ts';
import { parseFloatPy, parseIntPy, strip } from '../../core/text.ts';
import { checkConservation, checkTodaySpend, type ConservationCheck } from '../../domain/budget.ts';
import type { Chat, TxKind } from '../../domain/models.ts';
import * as categories from '../../storage/categories.ts';
import * as txRepo from '../../storage/transactions.ts';
import { answer, answerCallback, button, type Ctx, editText, kb, type Keyboard, matchCommand } from '../context.ts';
import { type FsmData, States } from '../fsm.ts';
import { inState, router } from '../router.ts';

const KIND_LABELS: Record<TxKind, string> = {
  income: '💰 Доход',
  expense: '💸 Расход',
  saving: '🐷 Накопление',
  withdrawal: '💵 Возврат',
};
const isKind = (k: string): k is TxKind => Object.hasOwn(KIND_LABELS, k);

const CANCEL_ROW = [button('❌ Отмена', 'addno')];

export function blockLine(check: ConservationCheck, currency: string, hide: boolean): string {
  if (check.violated === 'savings') {
    return `🚫 Не могу записать: в копилке только ${hideMoney(`${fixed2(check.savingsBase)} ${currency}`, hide)}.`;
  }
  return `🚫 Не могу записать: в кошельке только ${hideMoney(`${fixed2(check.walletBase)} ${currency}`, hide)}.`;
}

async function renderConfirm(ctx: Ctx, data: FsmData, amount: number, isLump: boolean): Promise<[string, InlineKeyboardMarkup]> {
  const chat: Chat = ctx.chat;
  const kind = data.kind as TxKind;
  const hide = false; // the preview is always visible; the spoiler applies only after saving
  const flag = kind === 'expense' && isLump ? ' [разовая]' : '';
  const lines = [
    'Подтверди:',
    '',
    KIND_LABELS[kind],
    `Категория: ${esc(String(data.category_name))}${flag}`,
    `Сумма: ${hideMoney(`${fixed2(amount)} ${chat.currency}`, hide)}`,
  ];
  if (kind === 'expense' && !isLump) {
    const check = await checkTodaySpend(ctx.db, chat.id, chat.timezone, chat.payDay, amount, ctx.now, chat.maxDailyPlan);
    if (check.over) {
      lines.push(
        '',
        `⚠ Сегодня уже потрачено ${hideMoney(`${fixed2(check.todaySpent)} ${chat.currency}`, hide)}. ` +
          `После операции будет ${hideMoney(fixed2(check.todayAfter), hide)}, ` +
          `таргет ${hideMoney(fixed2(check.targetDay), hide)}. Превышение: +${hideMoney(fixed2(check.by), hide)}.`,
      );
    }
  }
  const conservation = await checkConservation(ctx.db, chat.id, chat.timezone, chat.payDay, [[kind, amount]], ctx.now);
  const rows: Keyboard = [];
  if (conservation.ok) rows.push([button('✅ Сохранить', 'addok')]);
  else lines.push('', blockLine(conservation, chat.currency, hide));
  if (kind === 'expense') rows.push([button(isLump ? '🔁 Сделать ежедневной' : '🔁 Сделать разовой', 'addlump')]);
  rows.push(CANCEL_ROW);
  return [lines.join('\n'), kb(rows)];
}

export const addRouter = router({
  messages: [
    async (ctx, msg) => {
      if (!(await matchCommand(ctx, msg, 'cancel'))) return false;
      if ((await ctx.fsm.getState()) === null) {
        await answer(ctx, msg, 'Нет активного диалога.');
        return true;
      }
      await ctx.fsm.clear();
      await answer(ctx, msg, 'Отменено.');
      return true;
    },
    async (ctx, msg) => {
      if (!(await matchCommand(ctx, msg, 'add'))) return false;
      await ctx.fsm.clear();
      await ctx.fsm.setState(States.addKind);
      await ctx.fsm.updateData({ chat_db_id: ctx.chat.id, currency: ctx.chat.currency });
      const rows: Keyboard = (Object.keys(KIND_LABELS) as TxKind[]).map((k) => [button(KIND_LABELS[k], `addk:${k}`)]);
      rows.push(CANCEL_ROW);
      await answer(ctx, msg, 'Что записываем?', { reply_markup: kb(rows) });
      return true;
    },
    async (ctx, msg) => {
      if (!(await inState(ctx, States.addAmount)) || !msg.text) return false;
      const raw = strip(msg.text);
      if (raw.startsWith('/')) return true; // swallowed, as in the original bot
      const amount = parseFloatPy(raw.replace(/,/g, '.'));
      if (amount === null) {
        await answer(ctx, msg, 'Не похоже на число. Попробуй ещё раз или /cancel.');
        return true;
      }
      if (amount <= 0) {
        await answer(ctx, msg, 'Сумма должна быть больше нуля.');
        return true;
      }
      const data = await ctx.fsm.getData();
      await ctx.fsm.updateData({ amount, is_lump_sum: false });
      await ctx.fsm.setState(States.addConfirm);
      const [text, markup] = await renderConfirm(ctx, data, amount, false);
      await answer(ctx, msg, text, { reply_markup: markup, parse_mode: 'HTML' });
      return true;
    },
  ],
  callbacks: [
    async (ctx, cb) => {
      if (!(await inState(ctx, States.addKind)) || !cb.data?.startsWith('addk:')) return false;
      const kind = cb.data.slice('addk:'.length);
      if (!isKind(kind)) {
        await answerCallback(ctx, cb, 'Invalid kind', true);
        return true;
      }
      const data = await ctx.fsm.getData();
      const chatDbId = data.chat_db_id as number;
      if (kind === 'withdrawal') {
        const cat = await categories.ensureWithdrawalCategory(ctx.db, chatDbId, ctx.now);
        await ctx.fsm.updateData({ kind, category_id: cat.id, category_name: cat.name });
        await ctx.fsm.setState(States.addAmount);
        if (cb.message) {
          await editText(ctx, cb.message, `${KIND_LABELS[kind]} → ${cat.name}\n\nВведи сумму (например: 5000 или 5000.50).`);
        }
        await answerCallback(ctx, cb);
        return true;
      }
      const cats = await categories.listForChat(ctx.db, chatDbId, kind);
      if (cats.length === 0) {
        if (cb.message) await editText(ctx, cb.message, `Нет категорий для «${KIND_LABELS[kind]}». Добавим позже.`);
        await ctx.fsm.clear();
        await answerCallback(ctx, cb);
        return true;
      }
      await ctx.fsm.updateData({ kind });
      await ctx.fsm.setState(States.addCategory);
      const rows: Keyboard = [];
      for (let i = 0; i < cats.length; i += 2) {
        rows.push(cats.slice(i, i + 2).map((c) => button(c.name, `addc:${c.id}`)));
      }
      rows.push(CANCEL_ROW);
      if (cb.message) await editText(ctx, cb.message, `${KIND_LABELS[kind]} — выбери категорию:`, kb(rows));
      await answerCallback(ctx, cb);
      return true;
    },
    async (ctx, cb) => {
      if (!(await inState(ctx, States.addCategory)) || !cb.data?.startsWith('addc:')) return false;
      const categoryId = parseIntPy(cb.data.slice('addc:'.length));
      if (categoryId === null) {
        await answerCallback(ctx, cb, 'Invalid category id', true);
        return true;
      }
      const cat = await categories.getById(ctx.db, categoryId);
      if (!cat) {
        await answerCallback(ctx, cb, 'Категория не найдена', true);
        return true;
      }
      const data = await ctx.fsm.getData();
      await ctx.fsm.updateData({ category_id: cat.id, category_name: cat.name });
      await ctx.fsm.setState(States.addAmount);
      if (cb.message) {
        await editText(
          ctx,
          cb.message,
          `${KIND_LABELS[data.kind as TxKind]} → ${cat.name}\n\nВведи сумму (например: 76 или 76.50).`,
        );
      }
      await answerCallback(ctx, cb);
      return true;
    },
    async (ctx, cb) => {
      if (!(await inState(ctx, States.addConfirm)) || cb.data !== 'addlump') return false;
      const data = await ctx.fsm.getData();
      const lump = !data.is_lump_sum;
      await ctx.fsm.updateData({ is_lump_sum: lump });
      const [text, markup] = await renderConfirm(ctx, data, data.amount as number, lump);
      if (cb.message) {
        try {
          await editText(ctx, cb.message, text, markup, true);
        } catch {
          // unchanged
        }
      }
      await answerCallback(ctx, cb, 'Тип переключён');
      return true;
    },
    async (ctx, cb) => {
      if (!(await inState(ctx, States.addConfirm)) || cb.data !== 'addok') return false;
      const data = await ctx.fsm.getData();
      const chat = ctx.chat;
      const isLump = Boolean(data.is_lump_sum);
      const kind = data.kind as TxKind;
      const amount = data.amount as number;
      const check = await checkConservation(ctx.db, chat.id, chat.timezone, chat.payDay, [[kind, amount]], ctx.now);
      if (!check.ok) {
        // An alert is plain text, no spoiler possible: with hide on, mask the number.
        const text = chat.hideAmounts
          ? 'Не могу записать — операция уведёт баланс в минус.'
          : blockLine(check, data.currency as string, false);
        await answerCallback(ctx, cb, text, true);
        return true;
      }
      const tx = await txRepo.create(
        ctx.db,
        {
          chatId: data.chat_db_id as number,
          categoryId: data.category_id as number,
          amount,
          kind,
          source: 'manual',
          addedByTgUserId: cb.from.id,
          isLumpSum: isLump,
        },
        ctx.now,
      );
      await ctx.fsm.clear();
      if (cb.message) {
        const lumpMark = isLump ? ' [разовая]' : '';
        const money = hideMoney(`${fixed2(tx.amount)} ${data.currency}`, chat.hideAmounts);
        await editText(
          ctx,
          cb.message,
          `✅ Записано (id=${tx.id})\n\n${KIND_LABELS[tx.kind]} · ${esc(String(data.category_name))}${lumpMark} · ${money}`,
          null,
          true,
        );
      }
      await answerCallback(ctx, cb, 'Записано');
      console.log(
        `tx created id=${tx.id} chat_db_id=${data.chat_db_id} kind=${tx.kind} amount=${tx.amount} ` +
          `category=${data.category_name} lump=${isLump}`,
      );
      return true;
    },
    async (ctx, cb) => {
      if (cb.data !== 'addno') return false;
      await ctx.fsm.clear();
      if (cb.message) {
        try {
          await editText(ctx, cb.message, 'Отменено.');
        } catch {
          // unchanged
        }
      }
      await answerCallback(ctx, cb, 'Отменено');
      return true;
    },
  ],
});
