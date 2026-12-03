// /settings: one panel with every per-chat setting.
import type { CallbackQuery, InlineKeyboardMarkup, Message } from '@grammyjs/types';
import { hideMoney } from '../../core/format.ts';
import { fixed2, pad2 } from '../../core/num.ts';
import { parseFloatPy, parseIntPy, strip } from '../../core/text.ts';
import type { Chat } from '../../domain/models.ts';
import * as chats from '../../storage/chats.ts';
import * as schedule from '../../storage/schedule.ts';
import { answer, answerCallback, button, type Ctx, editText, kb, type Keyboard, matchCommand, safeEdit } from '../context.ts';
import { type FsmData, type State, States } from '../fsm.ts';
import { dataStartsWith, inState, type MessageRoute, router } from '../router.ts';
import { parseHhmm } from './reports.ts';

const PERIOD_LABEL: Record<schedule.Period, string> = { day: 'День', week: 'Неделя', month: 'Месяц' };
const THEME_WORD: Record<string, string> = { light: 'светлая', dark: 'тёмная' };

const onoff = (v: boolean) => (v ? 'вкл' : 'выкл');
const themeWord = (chat: Chat) => THEME_WORD[chat.chartTheme] ?? chat.chartTheme;
const paydayWord = (chat: Chat) => (chat.payDay ? `${chat.payDay} число` : 'календарный месяц');

function maxplanWord(chat: Chat): string {
  if (chat.maxDailyPlan === null) return 'не задан';
  return hideMoney(`${fixed2(chat.maxDailyPlan)} ${chat.currency}`, chat.hideAmounts);
}

type Schedule = Map<schedule.Period, [number, number]>;

async function scheduleMap(db: D1Database, chatId: number): Promise<Schedule> {
  return new Map((await schedule.listForChat(db, chatId)).map(([p, h, m]) => [p, [h, m]]));
}

function panel(chat: Chat, sched: Schedule): [string, InlineKeyboardMarkup] {
  const lines = [
    '⚙️ <b>Настройки этого чата</b>',
    '',
    `🔕 Тихий режим — ${onoff(chat.silent)}`,
    `🙈 Скрывать суммы — ${onoff(chat.hideAmounts)}`,
    `🐷 Скрывать копилку — ${onoff(chat.hideSavings)}`,
    `🎨 Тема графиков — ${themeWord(chat)}`,
    '',
    `💰 День зарплаты — ${paydayWord(chat)}`,
    `🎯 Потолок плана — ${maxplanWord(chat)}`,
    '',
    '📊 Авто-отчёты:',
  ];
  // Short settings go two per row so the header with the values doesn't scroll away.
  const rows: Keyboard = [
    [button(`🔕 Тихий: ${onoff(chat.silent)}`, 'set:tog:silent'), button(`🙈 Суммы: ${onoff(chat.hideAmounts)}`, 'set:tog:hide')],
    [button(`🐷 Копилка: ${onoff(chat.hideSavings)}`, 'set:tog:savings'), button(`🎨 Тема: ${themeWord(chat)}`, 'set:tog:theme')],
    [button('💰 День зарплаты', 'set:payday'), button('🎯 Потолок плана', 'set:maxplan')],
  ];
  for (const period of schedule.PERIODS) {
    const hm = sched.get(period);
    const when = hm ? `${pad2(hm[0])}:${pad2(hm[1])}` : null;
    lines.push(`• ${PERIOD_LABEL[period]} — ${when ?? 'выкл'}`);
    rows.push([
      button(when ? `📊 ${PERIOD_LABEL[period]} ${when} — изменить` : `📊 ${PERIOD_LABEL[period]} — включить`, `set:ar:${period}`),
    ]);
  }
  rows.push([button('📂 Категории', 'cat:list'), button('📋 Порядок команд', 'cmd:list')]);
  rows.push([button('Закрыть', 'set:close')]);
  return [lines.join('\n'), kb(rows)];
}

async function rerender(ctx: Ctx, cb: CallbackQuery, chat: Chat): Promise<void> {
  const [text, markup] = panel(chat, await scheduleMap(ctx.db, chat.id));
  await safeEdit(ctx, cb, text, markup);
  await answerCallback(ctx, cb);
}

const CANCEL = kb([[button('❌ Отмена', 'set:cancel')]]);

function panelRef(cb: CallbackQuery): FsmData {
  return {
    panel_chat_id: cb.message ? cb.message.chat.id : null,
    panel_message_id: cb.message ? cb.message.message_id : null,
  };
}

async function enterReply(ctx: Ctx, cb: CallbackQuery, state: State, prompt: string): Promise<void> {
  await ctx.fsm.setState(state);
  await ctx.fsm.updateData(panelRef(cb));
  await safeEdit(ctx, cb, prompt, CANCEL);
  await answerCallback(ctx, cb);
}

async function onCallback(ctx: Ctx, cb: CallbackQuery): Promise<void> {
  const parts = cb.data!.split(':');
  const action = parts[1] ?? '';
  const chat = ctx.chat;
  if (action === 'tog') {
    const key = parts[2];
    if (key === undefined) throw new RangeError('no key');
    let fresh: Chat | null;
    if (key === 'silent') fresh = await chats.setSilent(ctx.db, chat.id, !chat.silent);
    else if (key === 'hide') fresh = await chats.setHideAmounts(ctx.db, chat.id, !chat.hideAmounts);
    else if (key === 'savings') fresh = await chats.setHideSavings(ctx.db, chat.id, !chat.hideSavings);
    else if (key === 'theme') fresh = await chats.setChartTheme(ctx.db, chat.id, chat.chartTheme === 'light' ? 'dark' : 'light');
    else return void (await answerCallback(ctx, cb));
    console.log(`settings toggle ${key} chat_db_id=${chat.id}`);
    return rerender(ctx, cb, fresh ?? chat);
  }
  if (action === 'ar') {
    const period = parts[2];
    if (period === undefined) throw new RangeError('no period');
    if (!schedule.isPeriod(period)) return void (await answerCallback(ctx, cb));
    await ctx.fsm.setState(States.autoreportTime);
    await ctx.fsm.updateData({ ar_period: period, ...panelRef(cb) });
    await safeEdit(
      ctx,
      cb,
      `Авто-отчёт «${PERIOD_LABEL[period].toLowerCase()}» — пришли время ответом в формате ЧЧ:ММ (например 21:00).\n` +
        'Чтобы выключить — напиши off.',
      CANCEL,
    );
    return void (await answerCallback(ctx, cb));
  }
  if (action === 'payday') {
    return enterReply(
      ctx,
      cb,
      States.payday,
      `💰 День зарплаты — сейчас ${paydayWord(chat)}.\nПришли число 1–31 ответом, или off (вернуть календарный месяц).`,
    );
  }
  if (action === 'maxplan') {
    return enterReply(
      ctx,
      cb,
      States.maxplan,
      `🎯 Потолок дневного плана — сейчас ${maxplanWord(chat)}.\nПришли сумму ответом, или off (снять потолок).`,
    );
  }
  if (action === 'cancel') {
    await ctx.fsm.clear();
    return rerender(ctx, cb, chat);
  }
  if (action === 'close') {
    await safeEdit(ctx, cb, 'Настройки закрыты. Открыть снова — /settings.', null);
    return void (await answerCallback(ctx, cb));
  }
  await answerCallback(ctx, cb);
}

// After a typed value: refresh the panel where it was, or post a new one.
async function rerenderPanel(ctx: Ctx, msg: Message, data: FsmData): Promise<void> {
  const fresh = await chats.getById(ctx.db, ctx.chat.id);
  if (!fresh) return;
  const [text, markup] = panel(fresh, await scheduleMap(ctx.db, fresh.id));
  const chatId = data.panel_chat_id as number | null | undefined;
  const messageId = data.panel_message_id as number | null | undefined;
  if (chatId != null && messageId != null) {
    try {
      await editText(ctx, { chat: { id: chatId }, message_id: messageId }, text, markup, true);
      return;
    } catch {
      // fall through to a new message
    }
  }
  await answer(ctx, msg, text, { reply_markup: markup, parse_mode: 'HTML' });
}

function stateRoute(state: State, run: (ctx: Ctx, msg: Message) => Promise<void>): MessageRoute {
  return async (ctx, msg) => {
    if (!(await inState(ctx, state))) return false;
    await run(ctx, msg);
    return true;
  };
}

export const settingsRouter = router({
  messages: [
    async (ctx, msg) => {
      if (!(await matchCommand(ctx, msg, 'settings'))) return false;
      const [text, markup] = panel(ctx.chat, await scheduleMap(ctx.db, ctx.chat.id));
      await answer(ctx, msg, text, { reply_markup: markup, parse_mode: 'HTML' });
      return true;
    },
    stateRoute(States.autoreportTime, async (ctx, msg) => {
      const raw = strip(msg.text ?? '').toLowerCase();
      if (raw.startsWith('/')) return;
      const data = await ctx.fsm.getData();
      const period = data.ar_period;
      if (!schedule.isPeriod(period)) return ctx.fsm.clear();
      if (['off', 'выкл', 'выключить'].includes(raw)) {
        await schedule.disable(ctx.db, ctx.chat.id, period);
        console.log(`settings autoreport off ${period} chat_db_id=${ctx.chat.id}`);
      } else {
        const hm = parseHhmm(raw);
        if (!hm) {
          await answer(ctx, msg, 'Время в формате ЧЧ:ММ, например 21:00. Или напиши off, чтобы выключить.');
          return;
        }
        await schedule.setSchedule(ctx.db, ctx.chat.id, period, hm[0], hm[1]);
        console.log(`settings autoreport set ${period} ${pad2(hm[0])}:${pad2(hm[1])} chat_db_id=${ctx.chat.id}`);
      }
      await ctx.fsm.clear();
      await rerenderPanel(ctx, msg, data);
    }),
    stateRoute(States.payday, async (ctx, msg) => {
      const raw = strip(msg.text ?? '').toLowerCase();
      if (raw.startsWith('/')) return;
      if (raw === 'off' || raw === 'выкл') {
        await chats.setPayDay(ctx.db, ctx.chat.id, null);
      } else {
        const value = parseIntPy(raw);
        if (value === null) return void (await answer(ctx, msg, 'Нужно число 1–31, например 10. Или напиши off.'));
        if (value < 1 || value > 31) return void (await answer(ctx, msg, 'Число должно быть от 1 до 31. Или напиши off.'));
        await chats.setPayDay(ctx.db, ctx.chat.id, value);
      }
      const data = await ctx.fsm.getData();
      await ctx.fsm.clear();
      await rerenderPanel(ctx, msg, data);
    }),
    stateRoute(States.maxplan, async (ctx, msg) => {
      const raw = strip(msg.text ?? '').toLowerCase().replace(/,/g, '.');
      if (raw.startsWith('/')) return;
      if (raw === 'off' || raw === 'выкл') {
        await chats.setMaxDailyPlan(ctx.db, ctx.chat.id, null);
      } else {
        const value = parseFloatPy(raw);
        if (value === null) return void (await answer(ctx, msg, 'Не похоже на число. Пришли сумму или напиши off.'));
        if (value <= 0) return void (await answer(ctx, msg, 'Сумма должна быть больше нуля. Или напиши off.'));
        await chats.setMaxDailyPlan(ctx.db, ctx.chat.id, value);
      }
      const data = await ctx.fsm.getData();
      await ctx.fsm.clear();
      await rerenderPanel(ctx, msg, data);
    }),
  ],
  callbacks: [
    async (ctx, cb) => {
      if (!dataStartsWith(cb, 'set:')) return false;
      try {
        await onCallback(ctx, cb);
      } catch (e) {
        if (!(e instanceof RangeError)) throw e;
        console.error(`malformed settings callback: ${cb.data}`);
        await answerCallback(ctx, cb, 'Ошибка данных кнопки', true);
      }
      return true;
    },
  ],
});
