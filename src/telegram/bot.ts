// One Telegram update: access check, then the routers in the original order.
import type { Chat as TgChat, Update, User } from '@grammyjs/types';
import type { Ai } from '../ai/index.ts';
import type { ChartRenderer } from '../reports/render.ts';
import type { Chat } from '../domain/models.ts';
import * as categories from '../storage/categories.ts';
import * as chats from '../storage/chats.ts';
import * as users from '../storage/users.ts';
import type { Api } from './api.ts';
import type { Ctx } from './context.ts';
import { Fsm } from './fsm.ts';
import { addRouter } from './handlers/add.ts';
import { adminRouter } from './handlers/admin.ts';
import { authRouter } from './handlers/auth.ts';
import { categoriesRouter } from './handlers/categories.ts';
import { commandOrderRouter } from './handlers/commandOrder.ts';
import { commonRouter } from './handlers/common.ts';
import { findRouter } from './handlers/find.ts';
import { reportsRouter } from './handlers/reports.ts';
import { settingsRouter } from './handlers/settings.ts';
import { textRouter } from './handlers/text.ts';
import { txEditRouter } from './handlers/txEdit.ts';
import type { Router } from './router.ts';

export interface Deps {
  db: D1Database;
  api: Api;
  adminId: number;
  now: number;
  ai: Ai;
  charts: ChartRenderer;
  newSid: () => string;
}

const ROUTERS: Router[] = [
  adminRouter,
  authRouter,
  addRouter,
  txEditRouter,
  reportsRouter,
  findRouter,
  categoriesRouter,
  settingsRouter,
  commandOrderRouter,
  textRouter,
  commonRouter,
];

function eventChatAndUser(update: Update): [TgChat | null, User | null] {
  if (update.message) return [update.message.chat, update.message.from ?? null];
  if (update.edited_message) return [update.edited_message.chat, update.edited_message.from ?? null];
  if (update.callback_query?.message) return [update.callback_query.message.chat, update.callback_query.from];
  return [null, null];
}

function titleFor(chat: TgChat, user: User | null): string | null {
  if (chat.type === 'private') {
    if (user) return users.displayName(user);
    return chat.first_name || chat.username || null;
  }
  return chat.title ?? null;
}

function accessRequestText(chat: Chat, user: User | null): string {
  const esc = (s: string) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#x27;');
  const lines = ['New chat is requesting access.', '', `Type: ${chat.kind}`, `Chat ID: <code>${chat.telegramChatId}</code>`];
  if (chat.title) lines.push(`Title: ${esc(chat.title)}`);
  if (user) lines.push(`Requested by: ${esc(users.displayName(user))} (user_id=<code>${user.id}</code>)`);
  return lines.join('\n');
}

async function dmAdmin(deps: Deps, chat: Chat, user: User | null): Promise<void> {
  const id = chat.telegramChatId;
  try {
    await deps.api.sendMessage(deps.adminId, accessRequestText(chat, user), {
      parse_mode: 'HTML',
      disable_notification: false,
      reply_markup: {
        inline_keyboard: [
          [{ text: '🟢 Принять', callback_data: `auth:approve:${id}` }],
          [
            { text: '🟡 Отклонить', callback_data: `auth:decline:${id}` },
            { text: '🔴 Заблокировать', callback_data: `auth:block:${id}` },
          ],
        ],
      },
    });
  } catch (e) {
    console.error(`failed to DM admin about chat ${id}: ${e}`);
  }
}

// Chat-as-tenant gate: unknown chats become pending and the admin gets a request;
// only active chats reach the routers.
async function authorize(deps: Deps, update: Update, tgChat: TgChat, user: User | null): Promise<Chat | null> {
  const { db, now, adminId } = deps;
  if (user) await users.upsert(db, user.id, user.username ?? null, user.first_name ?? null, user.last_name ?? null, now);

  let chat = await chats.getByTgId(db, tgChat.id);
  const adminPrivate = user !== null && user.id === adminId && tgChat.type === 'private' && tgChat.id === adminId;
  if (chat === null && adminPrivate) {
    chat = await chats.ensureAdminChat(db, tgChat.id, titleFor(tgChat, user), now);
    const inserted = await categories.seedForChat(db, chat.id, now);
    console.log(`admin chat bootstrapped tg_chat_id=${tgChat.id}, seeded ${inserted} categories`);
  } else if (adminPrivate && chat !== null && chat.status !== 'active') {
    console.warn(`admin chat tg_chat_id=${tgChat.id} had status=${chat.status}, restoring to active`);
    chat = await chats.ensureAdminChat(db, tgChat.id, titleFor(tgChat, user), now);
  }

  if (chat === null) {
    chat = await chats.createPending(db, tgChat.id, tgChat.type, titleFor(tgChat, user), now);
    console.log(`new chat pending tg_chat_id=${tgChat.id} kind=${tgChat.type} requested_by=${user?.id ?? null}`);
    if (update.message) {
      try {
        await deps.api.sendMessage(
          update.message.chat.id,
          'Доступ ограничен. Запрос отправлен администратору, дождись подтверждения.',
          update.message.is_topic_message ? { message_thread_id: update.message.message_thread_id } : {},
        );
      } catch (e) {
        console.error(`failed to send 'access restricted' reply: ${e}`);
      }
    }
    await dmAdmin(deps, chat, user);
    return null;
  }

  await chats.updateTitle(db, tgChat.id, titleFor(tgChat, user));
  if (chat.status === 'active') return chat;
  if (chat.status !== 'pending' && chat.status !== 'blocked') {
    console.warn(`unknown chat status ${chat.status} for tg_chat_id=${tgChat.id}, passing through`);
    return chat;
  }
  return null;
}

export async function handleUpdate(deps: Deps, update: Update): Promise<void> {
  const [tgChat, user] = eventChatAndUser(update);
  if (!tgChat) return;
  const chat = await authorize(deps, update, tgChat, user);
  if (!chat) return;

  const fsm = new Fsm(deps.db, tgChat.id, user?.id ?? tgChat.id, deps.now);
  const ctx: Ctx = { db: deps.db, api: deps.api, now: deps.now, adminId: deps.adminId, update, chat, fsm, ai: deps.ai, charts: deps.charts, newSid: deps.newSid };
  if (update.message) {
    for (const r of ROUTERS) for (const route of r.messages) if (await route(ctx, update.message)) return;
  } else if (update.callback_query) {
    for (const r of ROUTERS) for (const route of r.callbacks) if (await route(ctx, update.callback_query)) return;
  }
}
