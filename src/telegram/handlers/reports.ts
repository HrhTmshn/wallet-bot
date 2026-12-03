import type { Message } from '@grammyjs/types';
import { cycleBounds, ddmmyyyy, toLocal } from '../../core/clock.ts';
import { hideMoney } from '../../core/format.ts';
import { fixed2, pad2 } from '../../core/num.ts';
import { isDigits, parseFloatPy, parseIntPy, splitWords, strip } from '../../core/text.ts';
import * as chats from '../../storage/chats.ts';
import * as schedule from '../../storage/schedule.ts';
import { periodBounds } from '../../reports/charts.ts';
import { sendReport } from '../../reports/reportSender.ts';
import { renderBalance, renderDay, renderMonth, renderSavings, renderWeek } from '../../reports/reports.ts';
import { answer, type CommandObject, type Ctx, matchCommand } from '../context.ts';
import { type MessageRoute, router } from '../router.ts';

function command(name: string, run: (ctx: Ctx, msg: Message, cmd: CommandObject) => Promise<void>): MessageRoute {
  return async (ctx, msg) => {
    const cmd = await matchCommand(ctx, msg, name);
    if (!cmd) return false;
    await run(ctx, msg, cmd);
    return true;
  };
}

const arg = (cmd: CommandObject) => strip(cmd.args ?? '').toLowerCase();

function cycleText(ctx: Ctx, payDay: number): string {
  const [start, end] = cycleBounds(ctx.chat.timezone, payDay, ctx.now);
  return `${ddmmyyyy(toLocal(start, ctx.chat.timezone))} — ${ddmmyyyy(toLocal(end, ctx.chat.timezone))}`;
}

const ON = ['on', 'вкл', '1'];
const OFF = ['off', 'выкл', '0'];

function toggle(
  name: string,
  current: (ctx: Ctx) => boolean,
  set: (db: D1Database, chatId: number, v: boolean) => Promise<unknown>,
  texts: { status: (on: boolean) => string; on: string; off: string; usage: string },
): MessageRoute {
  return command(name, async (ctx, msg, cmd) => {
    const a = arg(cmd);
    if (!a) return void (await answer(ctx, msg, texts.status(current(ctx))));
    if (ON.includes(a)) {
      await set(ctx.db, ctx.chat.id, true);
      return void (await answer(ctx, msg, texts.on));
    }
    if (OFF.includes(a)) {
      await set(ctx.db, ctx.chat.id, false);
      return void (await answer(ctx, msg, texts.off));
    }
    await answer(ctx, msg, texts.usage);
  });
}

export const CHART_PERIODS: Record<string, schedule.Period> = {
  day: 'day', день: 'day', сегодня: 'day', d: 'day',
  week: 'week', неделя: 'week', w: 'week',
  month: 'month', месяц: 'month', цикл: 'month', m: 'month',
};

const AUTOREPORT_WHEN: Record<schedule.Period, string> = {
  day: 'каждый день',
  week: 'каждый понедельник (за прошлую неделю)',
  month: 'в начале цикла — день зарплаты или 1-е (за прошлый цикл)',
};
export const AUTOREPORT_LABEL: Record<schedule.Period, string> = { day: 'день', week: 'неделя', month: 'месяц' };

export function parseHhmm(s: string): [number, number] | null {
  const colon = s.indexOf(':');
  if (colon < 0) return null;
  const hh = s.slice(0, colon);
  const mm = s.slice(colon + 1);
  if (!isDigits(hh) || !isDigits(mm)) return null;
  const h = Number(hh);
  const m = Number(mm);
  return h >= 0 && h <= 23 && m >= 0 && m <= 59 ? [h, m] : null;
}

const hhmm = (h: number, m: number) => `${pad2(h)}:${pad2(m)}`;

export const reportsRouter = router({
  messages: [
    command('day', async (ctx, msg) => {
      await answer(ctx, msg, await renderDay(ctx.db, ctx.chat, ctx.now), { parse_mode: 'HTML' });
    }),
    command('week', async (ctx, msg) => {
      await answer(ctx, msg, await renderWeek(ctx.db, ctx.chat, ctx.now), { parse_mode: 'HTML' });
    }),
    command('month', async (ctx, msg) => {
      await answer(ctx, msg, await renderMonth(ctx.db, ctx.chat, ctx.now), { parse_mode: 'HTML' });
    }),
    command('balance', async (ctx, msg) => {
      await answer(ctx, msg, await renderBalance(ctx.db, ctx.chat, ctx.now), { parse_mode: 'HTML' });
    }),

    command('setpayday', async (ctx, msg, cmd) => {
      const a = arg(cmd);
      if (!a) {
        const current = ctx.chat.payDay;
        if (current === null) {
          await answer(
            ctx,
            msg,
            'Pay day сейчас не задан → бюджет считается до конца календарного месяца.\n\n' +
              'Установить: /setpayday <число 1–31>\n' +
              'Сбросить:   /setpayday off',
          );
        } else {
          await answer(
            ctx,
            msg,
            `Pay day = ${current} число.\nТекущий цикл: ${cycleText(ctx, current)} (exclusive).\n\n` +
              'Изменить: /setpayday <число> или /setpayday off',
          );
        }
        return;
      }
      if (a === 'off') {
        await chats.setPayDay(ctx.db, ctx.chat.id, null);
        return void (await answer(ctx, msg, 'Pay day сброшен → бюджет снова считается до конца календарного месяца.'));
      }
      const value = parseIntPy(a);
      if (value === null) {
        return void (await answer(ctx, msg, 'Не похоже на число. Используй /setpayday <1–31> или /setpayday off.'));
      }
      if (value < 1 || value > 31) return void (await answer(ctx, msg, 'Число должно быть от 1 до 31.'));
      await chats.setPayDay(ctx.db, ctx.chat.id, value);
      await answer(ctx, msg, `Pay day = ${value} число.\nТекущий цикл: ${cycleText(ctx, value)} (exclusive).`);
    }),

    command('maxplan', async (ctx, msg, cmd) => {
      const a = arg(cmd).replace(/,/g, '.');
      const currency = ctx.chat.currency;
      const hide = ctx.chat.hideAmounts;
      if (!a) {
        const current = ctx.chat.maxDailyPlan;
        if (current === null) {
          await answer(
            ctx,
            msg,
            'Потолок дневного плана не задан → план = остаток бюджета / дней до конца цикла.\n\n' +
              'Установить: /maxplan <сумма>\n' +
              'Снять:      /maxplan off',
          );
        } else {
          await answer(
            ctx,
            msg,
            `Потолок дневного плана = ${hideMoney(`${fixed2(current)} ${currency}`, hide)}.\n` +
              'Если расчётный план выше — показываю потолок.\n\n' +
              'Изменить: /maxplan <сумма> или /maxplan off',
            { parse_mode: 'HTML' },
          );
        }
        return;
      }
      if (a === 'off') {
        await chats.setMaxDailyPlan(ctx.db, ctx.chat.id, null);
        return void (await answer(ctx, msg, 'Потолок дневного плана снят.'));
      }
      const value = parseFloatPy(a);
      if (value === null) {
        return void (await answer(ctx, msg, 'Не похоже на число. Используй /maxplan <сумма> или /maxplan off.'));
      }
      if (value <= 0) return void (await answer(ctx, msg, 'Сумма должна быть больше нуля.'));
      await chats.setMaxDailyPlan(ctx.db, ctx.chat.id, value);
      await answer(
        ctx,
        msg,
        `Потолок дневного плана = ${hideMoney(`${fixed2(value)} ${currency}`, hide)}.\n` +
          'Если расчётный план выше — показываю потолок, излишек копится к концу цикла.',
        { parse_mode: 'HTML' },
      );
    }),

    toggle('hide', (ctx) => ctx.chat.hideAmounts, chats.setHideAmounts, {
      status: (on) =>
        `Скрытие сумм сейчас ${on ? 'включено' : 'выключено'}.\n` +
        'Суммы прячутся под спойлер — тап открывает.\n\n' +
        'Включить:  /hide on\n' +
        'Выключить: /hide off',
      on: 'Суммы скрыты под спойлер. Тап по сумме — показать.',
      off: 'Суммы снова показываются открыто.',
      usage: 'Используй /hide on или /hide off.',
    }),
    toggle('silent', (ctx) => ctx.chat.silent, chats.setSilent, {
      status: (on) =>
        `Тихий режим сейчас ${on ? 'включён' : 'выключен'}.\n` +
        'Когда включён — ответы бота приходят без звука.\n\n' +
        'Включить:  /silent on\n' +
        'Выключить: /silent off',
      on: 'Тихий режим включён — ответы без звука.',
      off: 'Тихий режим выключен — звук вернулся.',
      usage: 'Используй /silent on или /silent off.',
    }),
    toggle('hidesavings', (ctx) => ctx.chat.hideSavings, chats.setHideSavings, {
      status: (on) =>
        `Скрытие накоплений сейчас ${on ? 'включено' : 'выключено'}.\n` +
        'Когда включено — копилка не показывается в /balance и /month, ' +
        'но продолжает вычитаться из кошелька. Посмотреть её отдельно — /savings.\n\n' +
        'Включить:  /hidesavings on\n' +
        'Выключить: /hidesavings off',
      on: 'Накопления скрыты из баланса. Посмотреть — /savings.',
      off: 'Накопления снова показываются в балансе.',
      usage: 'Используй /hidesavings on или /hidesavings off.',
    }),

    command('savings', async (ctx, msg) => {
      await answer(ctx, msg, await renderSavings(ctx.db, ctx.chat, ctx.now), { parse_mode: 'HTML' });
    }),

    command('chart', async (ctx, msg, cmd) => {
      let period: schedule.Period = 'month';
      let back = 0;
      for (const tok of splitWords((cmd.args ?? '').toLowerCase())) {
        if (Object.hasOwn(CHART_PERIODS, tok)) period = CHART_PERIODS[tok]!;
        else if (isDigits(tok)) back = parseIntPy(tok)!;
      }
      const sent = await sendReport(ctx, ctx.chat, period, back);
      if (!sent) {
        const [, , label] = periodBounds(ctx.chat, period, back, ctx.now);
        await answer(ctx, msg, `За период ${label} расходов нет — графика не будет.`);
      }
    }),

    command('autoreport', async (ctx, msg, cmd) => {
      const args = splitWords(strip(cmd.args ?? '').toLowerCase());
      const chatId = ctx.chat.id;
      if (args.length === 0) {
        const rows = await schedule.listForChat(ctx.db, chatId);
        if (rows.length) {
          const lines = rows.map(([p, h, m]) => `• ${AUTOREPORT_LABEL[p] ?? p} — ${hhmm(h, m)}`).join('\n');
          await answer(
            ctx,
            msg,
            'Авто-отчёты включены:\n' + lines + '\n\nВыключить один: /autoreport <период> off; все: /autoreport off',
          );
        } else {
          await answer(
            ctx,
            msg,
            'Авто-отчёты выключены (по умолчанию).\n\n' +
              'Включить: /autoreport day|week|month ЧЧ:ММ\n' +
              'Например: /autoreport month 21:00 — в день зарплаты в 21:00 за прошлый цикл.\n' +
              'Можно включить только нужные периоды, каждый со своим временем.',
          );
        }
        return;
      }
      if (args[0] === 'off') {
        await schedule.disableAll(ctx.db, chatId);
        return void (await answer(ctx, msg, 'Все авто-отчёты выключены.'));
      }
      const period = Object.hasOwn(CHART_PERIODS, args[0]!) ? CHART_PERIODS[args[0]!]! : null;
      if (!period) return void (await answer(ctx, msg, 'Период: day, week или month. Например: /autoreport month 21:00'));
      if (args.length < 2) {
        return void (await answer(ctx, msg, `Укажи время или off. Например: /autoreport ${args[0]} 21:00`));
      }
      if (args[1] === 'off') {
        await schedule.disable(ctx.db, chatId, period);
        return void (await answer(ctx, msg, `Авто-отчёт «${AUTOREPORT_LABEL[period]}» выключен.`));
      }
      const hm = parseHhmm(args[1]!);
      if (!hm) return void (await answer(ctx, msg, 'Время в формате ЧЧ:ММ, например 21:00.'));
      await schedule.setSchedule(ctx.db, chatId, period, hm[0], hm[1]);
      await answer(
        ctx,
        msg,
        `Готово: отчёт «${AUTOREPORT_LABEL[period]}» будет приходить ${AUTOREPORT_WHEN[period]} в ${hhmm(hm[0], hm[1])}.`,
      );
    }),

    command('charttheme', async (ctx, msg, cmd) => {
      const a = arg(cmd);
      if (['light', 'светлая', 'светлый'].includes(a)) {
        await chats.setChartTheme(ctx.db, ctx.chat.id, 'light');
        return void (await answer(ctx, msg, 'Тема графиков: светлая.'));
      }
      if (['dark', 'тёмная', 'темная', 'тёмный', 'темный'].includes(a)) {
        await chats.setChartTheme(ctx.db, ctx.chat.id, 'dark');
        return void (await answer(ctx, msg, 'Тема графиков: тёмная.'));
      }
      await answer(ctx, msg, `Тема графиков сейчас: ${ctx.chat.chartTheme}.\nПереключить: /charttheme light или /charttheme dark`);
    }),
  ],
});
