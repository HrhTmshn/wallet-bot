// /commands: reorder the slash menu.
import type { CallbackQuery, InlineKeyboardMarkup } from '@grammyjs/types';
import { parseIntPy, strip } from '../../core/text.ts';
import * as commandOrder from '../../storage/commandOrder.ts';
import { DESCRIPTIONS, moveDown, moveUp, setRank } from '../commands.ts';
import { answer, answerCallback, button, type Ctx, editText, kb, matchCommand, safeEdit } from '../context.ts';
import { States } from '../fsm.ts';
import { effectiveOrder, publishForChat } from '../menu.ts';
import { dataStartsWith, inState, router } from '../router.ts';

const LIST_TEXT =
  '📋 <b>Порядок команд</b>\n\n' +
  'Тап по команде — изменить её место в подсказке, которая всплывает при наборе / в строке ввода.';

const isAdminChat = (ctx: Ctx) => ctx.chat.telegramChatId === ctx.adminId;

function listMarkup(order: string[]): InlineKeyboardMarkup {
  return kb([
    ...order.map((name, i) => [button(`${i + 1}. /${name} — ${DESCRIPTIONS[name]}`, `cmd:open:${name}`)]),
    [button('↩ Сбросить', 'cmd:reset')],
    [button('Закрыть', 'cmd:close')],
  ]);
}

function card(order: string[], name: string): [string, InlineKeyboardMarkup] {
  const text = `<b>/${name}</b> — ${DESCRIPTIONS[name]}\n\nСейчас номер: ${order.indexOf(name) + 1} из ${order.length}`;
  return [
    text,
    kb([
      [button('⬆ Выше', `cmd:up:${name}`), button('⬇ Ниже', `cmd:down:${name}`)],
      [button('✏ Задать номер', `cmd:setn:${name}`)],
      [button('← К списку', 'cmd:list')],
    ]),
  ];
}

const orderFor = (ctx: Ctx) => effectiveOrder(ctx.db, ctx.chat.id, isAdminChat(ctx));

async function showList(ctx: Ctx, cb: CallbackQuery): Promise<void> {
  await safeEdit(ctx, cb, LIST_TEXT, listMarkup(await orderFor(ctx)));
  await answerCallback(ctx, cb);
}

async function showCard(ctx: Ctx, cb: CallbackQuery, name: string): Promise<void> {
  const order = await orderFor(ctx);
  if (!order.includes(name)) return showList(ctx, cb);
  const [text, markup] = card(order, name);
  await safeEdit(ctx, cb, text, markup);
  await answerCallback(ctx, cb);
}

async function onCallback(ctx: Ctx, cb: CallbackQuery): Promise<void> {
  const parts = cb.data!.split(':');
  const action = parts[1] ?? '';
  const name = parts[2] ?? '';
  const isAdmin = isAdminChat(ctx);
  switch (action) {
    case 'list':
      return showList(ctx, cb);
    case 'open':
      return showCard(ctx, cb, name);
    case 'up':
    case 'down': {
      const order = await orderFor(ctx);
      if (!order.includes(name)) return showList(ctx, cb);
      const next = action === 'up' ? moveUp(order, name, isAdmin) : moveDown(order, name, isAdmin);
      await commandOrder.saveOrder(ctx.db, ctx.chat.id, next);
      await publishForChat(ctx.api, ctx.db, ctx.chat, ctx.adminId);
      console.log(`command_order ${action} ${name} chat_db_id=${ctx.chat.id}`);
      const [text, markup] = card(next, name);
      await safeEdit(ctx, cb, text, markup);
      return void (await answerCallback(ctx, cb));
    }
    case 'setn': {
      const order = await orderFor(ctx);
      if (!order.includes(name)) return showList(ctx, cb);
      await ctx.fsm.setState(States.commandNumber);
      await ctx.fsm.updateData({
        cmd_name: name,
        panel_chat_id: cb.message ? cb.message.chat.id : null,
        panel_message_id: cb.message ? cb.message.message_id : null,
      });
      await safeEdit(
        ctx,
        cb,
        `<b>/${name}</b> — пришли номер ответом (целое число).\n1 — первая в списке, бо́льшие — ниже. Из ${order.length} команд.`,
        kb([[button('❌ Отмена', `cmd:cancel:${name}`)]]),
      );
      return void (await answerCallback(ctx, cb));
    }
    case 'cancel':
      await ctx.fsm.clear();
      return showCard(ctx, cb, name);
    case 'reset':
      await safeEdit(
        ctx,
        cb,
        'Сбросить порядок команд к стандартному?',
        kb([[button('↩ Да, сбросить', 'cmd:resetok')], [button('Отмена', 'cmd:list')]]),
      );
      return void (await answerCallback(ctx, cb));
    case 'resetok':
      await commandOrder.clear(ctx.db, ctx.chat.id);
      await publishForChat(ctx.api, ctx.db, ctx.chat, ctx.adminId);
      console.log(`command_order reset chat_db_id=${ctx.chat.id}`);
      return showList(ctx, cb);
    case 'close':
      await safeEdit(ctx, cb, 'Закрыто. Открыть снова — /commands.', null);
      return void (await answerCallback(ctx, cb));
    default:
      await answerCallback(ctx, cb);
  }
}

export const commandOrderRouter = router({
  messages: [
    async (ctx, msg) => {
      if (!(await matchCommand(ctx, msg, 'commands'))) return false;
      await answer(ctx, msg, LIST_TEXT, { reply_markup: listMarkup(await orderFor(ctx)), parse_mode: 'HTML' });
      return true;
    },
    async (ctx, msg) => {
      if (!(await inState(ctx, States.commandNumber))) return false;
      const raw = strip(msg.text ?? '');
      if (raw.startsWith('/')) return true;
      const data = await ctx.fsm.getData();
      const name = data.cmd_name as string | undefined;
      const order = await orderFor(ctx);
      if (name === undefined || !order.includes(name)) {
        await ctx.fsm.clear();
        return true;
      }
      const rank = parseIntPy(raw);
      if (rank === null) {
        await answer(ctx, msg, 'Нужно целое число, например 1. Или нажми Отмена.');
        return true;
      }
      const next = setRank(order, name, rank, isAdminChat(ctx));
      await commandOrder.saveOrder(ctx.db, ctx.chat.id, next);
      await publishForChat(ctx.api, ctx.db, ctx.chat, ctx.adminId);
      console.log(`command_order set ${name} -> ${rank} chat_db_id=${ctx.chat.id}`);
      const chatId = data.panel_chat_id as number | null | undefined;
      const messageId = data.panel_message_id as number | null | undefined;
      await ctx.fsm.clear();
      const [text, markup] = card(next, name);
      if (chatId != null && messageId != null) {
        try {
          await editText(ctx, { chat: { id: chatId }, message_id: messageId }, text, markup, true);
          return true;
        } catch {
          // fall through to a new message
        }
      }
      await answer(ctx, msg, text, { reply_markup: markup, parse_mode: 'HTML' });
      return true;
    },
  ],
  callbacks: [
    async (ctx, cb) => {
      if (!dataStartsWith(cb, 'cmd:')) return false;
      await onCallback(ctx, cb);
      return true;
    },
  ],
});
