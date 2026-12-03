import type { CallbackQuery, InlineKeyboardMarkup, Message, Update } from '@grammyjs/types';
import { splitFirst } from '../core/text.ts';
import type { Chat } from '../domain/models.ts';
import type { Ai } from '../ai/index.ts';
import type { ChartRenderer } from '../reports/render.ts';
import type { Api, SendOptions } from './api.ts';
import type { Fsm } from './fsm.ts';

export interface Ctx {
  db: D1Database;
  api: Api;
  now: number;
  adminId: number;
  update: Update;
  chat: Chat;
  fsm: Fsm;
  ai: Ai;
  charts: ChartRenderer;
  // id for a saved search (random in the bot, fixed in tests)
  newSid: () => string;
}

export type Keyboard = InlineKeyboardMarkup['inline_keyboard'];

export function kb(rows: Keyboard): InlineKeyboardMarkup {
  return { inline_keyboard: rows };
}

export const button = (text: string, data: string) => ({ text, callback_data: data });

// Message.answer: a new message in the same chat (and topic).
export function answer(ctx: Ctx, msg: Message, text: string, opts: SendOptions = {}): Promise<Message.TextMessage> {
  const thread = msg.is_topic_message ? { message_thread_id: msg.message_thread_id } : {};
  return ctx.api.sendMessage(msg.chat.id, text, { ...thread, ...opts });
}

// Message.reply: same, quoting the message.
export function reply(ctx: Ctx, msg: Message, text: string, opts: SendOptions = {}): Promise<Message.TextMessage> {
  return answer(ctx, msg, text, { ...opts, reply_parameters: { message_id: msg.message_id, chat_id: msg.chat.id } });
}

type Markup = InlineKeyboardMarkup | null;

export function editText(
  ctx: Ctx,
  msg: { chat: { id: number }; message_id: number },
  text: string,
  markup: Markup = null,
  html = false,
): Promise<Message.TextMessage> {
  return ctx.api.editMessageText(msg.chat.id, msg.message_id, text, {
    ...(html ? { parse_mode: 'HTML' as const } : {}),
    reply_markup: markup,
  });
}

export async function answerCallback(ctx: Ctx, cb: CallbackQuery, text?: string, showAlert = false): Promise<void> {
  await ctx.api.answerCallbackQuery(cb.id, text, showAlert);
}

// Edit the callback's message; errors (not modified, too old) are ignored.
export async function safeEdit(ctx: Ctx, cb: CallbackQuery, text: string, markup: Markup, html = true): Promise<void> {
  if (!cb.message) return;
  try {
    await editText(ctx, cb.message, text, markup, html);
  } catch {
    // same as before or gone: nothing to do
  }
}

export interface CommandObject {
  command: string;
  mention: string | null;
  args: string | null;
}

// aiogram's Command filter: "/cmd@mention args"; the mention must be this bot.
export function extractCommand(text: string): CommandObject & { prefix: string } | null {
  const parts = splitFirst(text);
  if (!parts) return null;
  const [full, args] = parts;
  const body = full.slice(1);
  const at = body.indexOf('@');
  return {
    prefix: full[0]!,
    command: at >= 0 ? body.slice(0, at) : body,
    mention: at >= 0 ? body.slice(at + 1) || null : null,
    args,
  };
}

export async function matchCommand(ctx: Ctx, msg: Message, name: string): Promise<CommandObject | null> {
  const text = msg.text || msg.caption;
  if (!text) return null;
  const cmd = extractCommand(text);
  if (!cmd || cmd.prefix !== '/') return null;
  if (cmd.mention) {
    const me = await ctx.api.getMe();
    if (me.username && cmd.mention.toLowerCase() !== me.username.toLowerCase()) return null;
  }
  return cmd.command === name ? cmd : null;
}
