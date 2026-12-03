// /categories: rename or delete a chat's categories.
import type { CallbackQuery, InlineKeyboardMarkup } from '@grammyjs/types';
import { esc } from '../../core/format.ts';
import { pyLen } from '../../core/num.ts';
import { parseIntPy, strip } from '../../core/text.ts';
import type { Category } from '../../domain/models.ts';
import * as categories from '../../storage/categories.ts';
import { answer, answerCallback, button, type Ctx, editText, kb, type Keyboard, matchCommand, safeEdit } from '../context.ts';
import { States } from '../fsm.ts';
import { dataStartsWith, inState, router } from '../router.ts';

const PROTECTED = new Set(['saving', 'withdrawal']);
const MAX_NAME_LEN = 30;
const KIND_LABEL: Record<string, string> = { income: 'Доход', expense: 'Расход', saving: 'Накопления', withdrawal: 'Возврат' };
const KIND_EMOJI: Record<string, string> = { income: '💰', expense: '💸', saving: '🐷', withdrawal: '💵' };
const LIST_TEXT = '📂 Категории\n\nНажми на категорию, чтобы переименовать или удалить.';

class BadData extends Error {}

function int(s: string | undefined): number {
  const n = s === undefined ? null : parseIntPy(s);
  if (n === null) throw new BadData();
  return n;
}

async function ownedCat(ctx: Ctx, id: number): Promise<Category | null> {
  const cat = await categories.getById(ctx.db, id);
  return cat && cat.chatId === ctx.chat.id ? cat : null;
}

async function listMarkup(ctx: Ctx): Promise<InlineKeyboardMarkup> {
  const rows: Keyboard = (await categories.listWithCounts(ctx.db, ctx.chat.id)).map(([cat, count]) => [
    button(`${KIND_EMOJI[cat.kind] ?? '•'} ${cat.name} (${count})`, `cat:open:${cat.id}`),
  ]);
  rows.push([button('Закрыть', 'cat:close')]);
  return kb(rows);
}

async function countFor(ctx: Ctx, categoryId: number): Promise<number> {
  for (const [cat, count] of await categories.listWithCounts(ctx.db, ctx.chat.id)) {
    if (cat.id === categoryId) return count;
  }
  return 0;
}

function card(cat: Category, count: number): [string, InlineKeyboardMarkup] {
  const lines = [`📂 <b>${esc(cat.name)}</b>`, `Тип: ${KIND_LABEL[cat.kind] ?? cat.kind}`, `Транзакций: ${count}`];
  const rows: Keyboard = [];
  if (PROTECTED.has(cat.kind)) {
    lines.push('', 'Служебная категория — изменять нельзя.');
  } else {
    rows.push([button('✏ Переименовать', `cat:ren:${cat.id}`)]);
    if (count === 0) rows.push([button('🗑 Удалить', `cat:del:${cat.id}`)]);
  }
  rows.push([button('← Назад', 'cat:list')]);
  return [lines.join('\n'), kb(rows)];
}

async function open(ctx: Ctx, cb: CallbackQuery, id: number): Promise<void> {
  const cat = await ownedCat(ctx, id);
  if (!cat) {
    await safeEdit(ctx, cb, 'Категория не найдена.', await listMarkup(ctx));
    return void (await answerCallback(ctx, cb));
  }
  const [text, markup] = card(cat, await countFor(ctx, cat.id));
  await safeEdit(ctx, cb, text, markup);
  await answerCallback(ctx, cb);
}

async function onCallback(ctx: Ctx, cb: CallbackQuery, parts: string[]): Promise<void> {
  const action = parts[1] ?? '';
  switch (action) {
    case 'list':
      await safeEdit(ctx, cb, LIST_TEXT, await listMarkup(ctx));
      return void (await answerCallback(ctx, cb));
    case 'close':
      await safeEdit(ctx, cb, 'Закрыто.', null);
      return void (await answerCallback(ctx, cb));
    case 'open':
      return open(ctx, cb, int(parts[2]));
    case 'ren': {
      const cat = await ownedCat(ctx, int(parts[2]));
      if (!cat || PROTECTED.has(cat.kind)) return void (await answerCallback(ctx, cb, 'Эту категорию изменять нельзя', true));
      await ctx.fsm.setState(States.renameCategory);
      await ctx.fsm.updateData({
        category_id: cat.id,
        prompt_chat_id: cb.message ? cb.message.chat.id : null,
        prompt_message_id: cb.message ? cb.message.message_id : null,
      });
      await safeEdit(
        ctx,
        cb,
        `Переименовать «${esc(cat.name)}».\n\nПришли новое имя одним сообщением (до ${MAX_NAME_LEN} символов).`,
        kb([[button('❌ Отмена', `cat:rcancel:${cat.id}`)]]),
      );
      return void (await answerCallback(ctx, cb));
    }
    case 'rcancel':
      await ctx.fsm.clear();
      return open(ctx, cb, int(parts[2]));
    case 'del': {
      const id = int(parts[2]);
      const cat = await ownedCat(ctx, id);
      if (!cat || PROTECTED.has(cat.kind) || (await countFor(ctx, cat.id)) !== 0) {
        await answerCallback(ctx, cb, 'Удалить нельзя', true);
        return open(ctx, cb, id);
      }
      await safeEdit(
        ctx,
        cb,
        `Удалить категорию «${esc(cat.name)}» навсегда? Транзакций в ней нет.`,
        kb([[button('🗑 Да, удалить', `cat:delok:${cat.id}`)], [button('Отмена', `cat:open:${cat.id}`)]]),
      );
      return void (await answerCallback(ctx, cb));
    }
    case 'delok': {
      const cat = await ownedCat(ctx, int(parts[2]));
      if (!cat || PROTECTED.has(cat.kind) || (await countFor(ctx, cat.id)) !== 0) {
        await answerCallback(ctx, cb, 'Удалить нельзя', true);
        return safeEdit(ctx, cb, 'Категория не найдена.', await listMarkup(ctx));
      }
      await categories.remove(ctx.db, cat.id);
      console.log(`category deleted id=${cat.id} chat_db_id=${ctx.chat.id} name=${cat.name}`);
      await safeEdit(ctx, cb, `Категория «${esc(cat.name)}» удалена.`, await listMarkup(ctx));
      return void (await answerCallback(ctx, cb, 'Удалено'));
    }
    default:
      await answerCallback(ctx, cb);
  }
}

export const categoriesRouter = router({
  messages: [
    async (ctx, msg) => {
      if (!(await matchCommand(ctx, msg, 'categories'))) return false;
      await answer(ctx, msg, LIST_TEXT, { reply_markup: await listMarkup(ctx) });
      return true;
    },
    async (ctx, msg) => {
      if (!(await inState(ctx, States.renameCategory))) return false;
      const raw = strip(msg.text ?? '');
      if (raw.startsWith('/')) return true; // swallowed, as in the original bot
      if (!raw) {
        await answer(ctx, msg, 'Имя не может быть пустым. Пришли название или /cancel.');
        return true;
      }
      if (pyLen(raw) > MAX_NAME_LEN) {
        await answer(ctx, msg, `Слишком длинно (макс ${MAX_NAME_LEN}). Попробуй короче.`);
        return true;
      }
      const data = await ctx.fsm.getData();
      const cat = await ownedCat(ctx, (data.category_id as number | undefined) ?? 0);
      if (!cat) {
        await ctx.fsm.clear();
        await answer(ctx, msg, 'Категория не найдена.');
        return true;
      }
      const taken = `Категория «${esc(raw)}» уже есть. Выбери другое имя.`;
      const existing = await categories.getByName(ctx.db, ctx.chat.id, raw);
      if (existing && existing.id !== cat.id) {
        await answer(ctx, msg, taken, { parse_mode: 'HTML' });
        return true;
      }
      try {
        await categories.rename(ctx.db, cat.id, raw);
      } catch (e) {
        // UNIQUE(chat_id, name): an archived category may hold the name
        if (!String(e).includes('UNIQUE constraint')) throw e;
        await answer(ctx, msg, taken, { parse_mode: 'HTML' });
        return true;
      }
      console.log(`category renamed id=${cat.id} chat_db_id=${ctx.chat.id} ${cat.name} -> ${raw}`);

      const updated = (await categories.getById(ctx.db, cat.id))!;
      const [cardText, cardKb] = card(updated, await countFor(ctx, cat.id));
      const text = `✅ «${esc(cat.name)}» → «${esc(raw)}»\n\n${cardText}`;
      const chatId = data.prompt_chat_id as number | null | undefined;
      const messageId = data.prompt_message_id as number | null | undefined;
      await ctx.fsm.clear();
      if (chatId != null && messageId != null) {
        try {
          await editText(ctx, { chat: { id: chatId }, message_id: messageId }, text, cardKb, true);
          return true;
        } catch {
          // fall through to a new message
        }
      }
      await answer(ctx, msg, text, { reply_markup: cardKb, parse_mode: 'HTML' });
      return true;
    },
  ],
  callbacks: [
    async (ctx, cb) => {
      if (!dataStartsWith(cb, 'cat:')) return false;
      try {
        await onCallback(ctx, cb, cb.data!.split(':'));
      } catch (e) {
        if (!(e instanceof BadData)) throw e;
        console.error(`malformed callback data: ${cb.data}`);
        await answerCallback(ctx, cb, 'Ошибка данных кнопки', true);
      }
      return true;
    },
  ],
});
