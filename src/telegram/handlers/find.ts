// /find: the bot asks what to look for; the reply goes to the AI, which turns it
// into a filter, and the prompt message becomes the result.
import type { InlineKeyboardMarkup, Message } from '@grammyjs/types';
import { AIRateLimited, AIProviderError } from '../../ai/errors.ts';
import type { ChatContext, SearchFilter as AiFilter } from '../../ai/schemas.ts';
import { ddmmyyyy, toLocal } from '../../core/clock.ts';
import { esc, hideMoney } from '../../core/format.ts';
import { fmtG } from '../../core/num.ts';
import { msToUs, usToMs } from '../../core/pytime.ts';
import type { Chat, TxKind } from '../../domain/models.ts';
import { renderListPage, toTxFilter } from '../../reports/txList.ts';
import * as categories from '../../storage/categories.ts';
import * as searches from '../../storage/searches.ts';
import * as txRepo from '../../storage/transactions.ts';
import { answer, type Ctx, editText, kb, matchCommand, reply } from '../context.ts';
import { router } from '../router.ts';
import { renderCard } from './txEdit.ts';

export const FIND_PROMPT =
  '🔎 Сообщи, что искать — ответь (reply) на это сообщение текстом или голосом.\n' +
  'Например: «расходы на сигареты за месяц», «всё дешевле 50», «долг другу».';

const KIND_LABEL: Record<TxKind, string> = {
  income: 'доходы',
  expense: 'расходы',
  saving: 'накопления',
  withdrawal: 'возвраты',
};

async function searchContext(ctx: Ctx): Promise<ChatContext> {
  const chat = ctx.chat;
  const [cats, notes] = await Promise.all([categories.listNonempty(ctx.db, chat.id), txRepo.distinctNotes(ctx.db, chat.id, 40)]);
  return {
    nowUs: msToUs(ctx.now),
    timezone: chat.timezone,
    currency: chat.currency,
    categories: cats.map((c) => ({ name: c.name, kind: c.kind })),
    learnedMappings: [],
    notes,
  };
}

function toFilter(f: AiFilter): searches.SearchFilter {
  return {
    noteKeywords: [...f.note_keywords],
    amountMin: f.amount_min,
    amountMax: f.amount_max,
    dateStart: f.date_start,
    dateEnd: f.date_end,
    categoryName: f.category_name,
    kind: f.kind,
  };
}

const amt = (value: number, chat: Chat) => `${fmtG(value)} ${chat.currency}`;

function dateRangeLabel(chat: Chat, f: searches.SearchFilter): string | null {
  const fmt = (us: number) => ddmmyyyy(toLocal(usToMs(us), chat.timezone));
  if (f.dateStart !== null && f.dateEnd !== null) return `${fmt(f.dateStart)} – ${fmt(f.dateEnd)}`;
  if (f.dateStart !== null) return `с ${fmt(f.dateStart)}`;
  if (f.dateEnd !== null) return `до ${fmt(f.dateEnd)}`;
  return null;
}

function header(chat: Chat, f: searches.SearchFilter): string {
  const parts: string[] = [];
  if (f.kind) parts.push(KIND_LABEL[f.kind] ?? f.kind);
  if (f.categoryName) parts.push(`категория «${esc(f.categoryName)}»`);
  if (f.noteKeywords.length) {
    const words = f.noteKeywords.map((k) => `«${esc(k)}»`).join(' / ');
    parts.push(f.noteKeywords.length === 1 ? `по слову ${words}` : `по словам ${words}`);
  }
  let amount: string | null = null;
  if (f.amountMin !== null && f.amountMax !== null) {
    amount = f.amountMin === f.amountMax ? `ровно ${amt(f.amountMin, chat)}` : `${amt(f.amountMin, chat)} – ${amt(f.amountMax, chat)}`;
  } else if (f.amountMin !== null) amount = `от ${amt(f.amountMin, chat)}`;
  else if (f.amountMax !== null) amount = `до ${amt(f.amountMax, chat)}`;
  if (amount !== null) parts.push(hideMoney(amount, chat.hideAmounts));
  const dates = dateRangeLabel(chat, f);
  if (dates) parts.push(dates);
  return `🔎 ${parts.length ? parts.join(' · ') : 'все транзакции'}`;
}

// The prompt the user replied to turns into the result, so nobody replies to it again.
async function show(ctx: Ctx, msg: Message, text: string, markup: InlineKeyboardMarkup | null = null): Promise<void> {
  const target = msg.reply_to_message;
  if (target) {
    try {
      await editText(ctx, target, text, markup, true);
      return;
    } catch (e) {
      console.error(`find: edit prompt failed, sending new message: ${e}`);
    }
  }
  await answer(ctx, msg, text, { ...(markup ? { reply_markup: markup } : {}), parse_mode: 'HTML' });
}

export async function handleFindReply(ctx: Ctx, msg: Message, text: string): Promise<boolean> {
  const target = msg.reply_to_message;
  if (!target) return false;
  const chat = ctx.chat;
  if (!(await searches.findPending(ctx.db, chat.id, target.message_id))) return false;

  let ai: AiFilter;
  try {
    ai = await ctx.ai.extractFilter(text, await searchContext(ctx));
  } catch (e) {
    // a busy service leaves the prompt alive: the user can reply again
    if (e instanceof AIRateLimited) {
      await reply(ctx, msg, 'Сервис поиска занят. Ответь на то же сообщение ещё раз через минуту.');
      return true;
    }
    if (!(e instanceof AIProviderError)) throw e;
    console.error(`search extractor failed chat=${chat.id}: ${e.message}`);
    await reply(ctx, msg, 'Не получилось разобрать запрос. Ответь ещё раз или вызови /find заново.');
    return true;
  }

  await searches.deletePending(ctx.db, chat.id, target.message_id);
  if (ai.clarification_needed) {
    await show(ctx, msg, `🤔 ${esc(ai.clarification_needed)}\n\nВызови /find и попробуй точнее.`);
    return true;
  }
  const filter = toFilter(ai);
  if (searches.isEmpty(filter)) {
    await show(ctx, msg, 'Не понял, что искать. Вызови /find и уточни запрос, или открой /transactions.');
    return true;
  }
  const head = header(chat, filter);
  const txFilter = toTxFilter(filter);
  const total = await txRepo.countByFilters(ctx.db, chat.id, txFilter);
  if (total === 0) {
    await show(ctx, msg, `${head}\n\nНичего не нашёл. Вызови /find и уточни, или открой /transactions.`);
    return true;
  }

  const sid = ctx.newSid();
  await searches.createSession(ctx.db, chat.id, sid, filter, head, ctx.now);
  if (total === 1) {
    const [tx] = await txRepo.listByFilters(ctx.db, chat.id, txFilter, 1, 0);
    const [body, markup] = await renderCard(ctx, tx!, { page: 0, sid });
    await show(ctx, msg, `${head}\n\n${body}`, markup);
  } else {
    const page = await renderListPage(ctx.db, chat, 0, sid);
    await show(ctx, msg, page.text, kb(page.keyboard));
  }
  return true;
}

export const findRouter = router({
  messages: [
    async (ctx, msg) => {
      if (!(await matchCommand(ctx, msg, 'find'))) return false;
      const sent = await answer(ctx, msg, FIND_PROMPT);
      await searches.createPending(ctx.db, ctx.chat.id, sent.message_id, ctx.now);
      console.log(`/find prompt chat=${ctx.chat.id} msg=${sent.message_id}`);
      return true;
    },
  ],
});
