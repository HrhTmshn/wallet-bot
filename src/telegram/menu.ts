// Per-chat slash menu. Only approved chats get one: hints stay hidden until approval.
import type { Chat } from '../domain/models.ts';
import * as commandOrder from '../storage/commandOrder.ts';
import type { Api } from './api.ts';
import { defaultOrder, menuFor, normalize } from './commands.ts';

export async function effectiveOrder(db: D1Database, chatId: number, isAdmin: boolean): Promise<string[]> {
  const custom = await commandOrder.getOrder(db, chatId);
  return custom.length ? normalize(custom, isAdmin) : defaultOrder(isAdmin);
}

export async function publishForChat(api: Api, db: D1Database, chat: Chat, adminId: number): Promise<void> {
  const isAdmin = chat.telegramChatId === adminId;
  const commands = menuFor(await effectiveOrder(db, chat.id, isAdmin), isAdmin);
  try {
    await api.call('setMyCommands', { commands, scope: { type: 'chat', chat_id: chat.telegramChatId } });
  } catch (e) {
    // Normal for chats the bot can't reach any more.
    console.warn(`publish chat menu skipped for ${chat.telegramChatId}: ${e}`);
  }
}

export async function clearForChat(api: Api, telegramChatId: number): Promise<void> {
  try {
    await api.call('deleteMyCommands', { scope: { type: 'chat', chat_id: telegramChatId } });
  } catch (e) {
    console.warn(`clear chat menu skipped for ${telegramChatId}: ${e}`);
  }
}
