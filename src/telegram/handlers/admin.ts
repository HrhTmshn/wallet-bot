import type { Message } from '@grammyjs/types';
import { esc } from '../../core/format.ts';
import { parseIntPy } from '../../core/text.ts';
import type { Chat } from '../../domain/models.ts';
import * as chats from '../../storage/chats.ts';
import * as users from '../../storage/users.ts';
import { answer, type CommandObject, type Ctx, matchCommand } from '../context.ts';
import { clearForChat, publishForChat } from '../menu.ts';
import { type MessageRoute, router } from '../router.ts';
import { ADMIN_EXTRA, HELP_TEXT, START_TEXT } from '../texts.ts';

const STATUS_ICON: Record<string, string> = { active: '🟢', pending: '🟡', blocked: '🔴' };

function isAdmin(ctx: Ctx, msg: Message): boolean {
  return msg.chat.type === 'private' && msg.chat.id === ctx.adminId && msg.from?.id === ctx.adminId;
}

function adminCommand(name: string, run: (ctx: Ctx, msg: Message, cmd: CommandObject) => Promise<void>): MessageRoute {
  return async (ctx, msg) => {
    const cmd = await matchCommand(ctx, msg, name);
    if (!cmd || !isAdmin(ctx, msg)) return false;
    await run(ctx, msg, cmd);
    return true;
  };
}

function chatArg(args: string | null): number | null {
  return args ? parseIntPy(args) : null;
}

async function chatDisplay(db: D1Database, chat: Chat): Promise<string> {
  if (chat.kind === 'private') {
    const user = await users.get(db, chat.telegramChatId);
    if (user) {
      const name = users.displayName({
        id: user.telegramUserId,
        username: user.username,
        first_name: user.firstName,
        last_name: user.lastName,
      });
      return `<a href="tg://user?id=${chat.telegramChatId}">${esc(name)}</a>`;
    }
  }
  return esc(chat.title || '(unnamed)');
}

export const adminRouter = router({
  messages: [
    adminCommand('start', async (ctx, msg) => {
      await answer(ctx, msg, START_TEXT + ADMIN_EXTRA, { parse_mode: 'HTML' });
    }),
    adminCommand('help', async (ctx, msg) => {
      await answer(ctx, msg, HELP_TEXT + ADMIN_EXTRA, { parse_mode: 'HTML' });
    }),
    adminCommand('chats', async (ctx, msg) => {
      const all = await chats.listAll(ctx.db);
      if (all.length === 0) {
        await answer(ctx, msg, 'No chats yet.');
        return;
      }
      const blocks: string[] = [];
      for (const c of all) {
        const icon = STATUS_ICON[c.status] ?? '⚪';
        blocks.push(
          `${icon} ${await chatDisplay(ctx.db, c)} — ${c.status}\n   id: <code>${c.telegramChatId}</code>, ${c.kind}`,
        );
      }
      await answer(ctx, msg, `Known chats (${all.length}):\n\n` + blocks.join('\n\n'), { parse_mode: 'HTML' });
    }),
    adminCommand('block', async (ctx, msg, cmd) => {
      const id = chatArg(cmd.args);
      if (id === null) return void (await answer(ctx, msg, 'Usage: /block <chat_id>'));
      if (id === ctx.adminId) return void (await answer(ctx, msg, 'Нельзя заблокировать свой собственный админ-чат.'));
      const chat = await chats.setStatus(ctx.db, id, 'blocked', ctx.now);
      if (!chat) return void (await answer(ctx, msg, `Chat ${id} not found.`));
      await clearForChat(ctx.api, id);
      await answer(ctx, msg, `Chat #${id} → blocked.`);
      console.log(`admin blocked chat_id=${id}`);
    }),
    adminCommand('unblock', async (ctx, msg, cmd) => {
      const id = chatArg(cmd.args);
      if (id === null) return void (await answer(ctx, msg, 'Usage: /unblock <chat_id>'));
      const chat = await chats.setStatus(ctx.db, id, 'active', ctx.now);
      if (!chat) return void (await answer(ctx, msg, `Chat ${id} not found.`));
      await publishForChat(ctx.api, ctx.db, chat, ctx.adminId);
      await answer(ctx, msg, `Chat #${id} → active.`);
      console.log(`admin unblocked chat_id=${id}`);
    }),
    adminCommand('forget', async (ctx, msg, cmd) => {
      const id = chatArg(cmd.args);
      if (id === null) return void (await answer(ctx, msg, 'Usage: /forget <chat_id>'));
      if (id === ctx.adminId) return void (await answer(ctx, msg, 'Нельзя забыть свой собственный админ-чат.'));
      if (!(await chats.deleteByTgId(ctx.db, id))) return void (await answer(ctx, msg, `Chat ${id} not found.`));
      await clearForChat(ctx.api, id);
      await answer(ctx, msg, `Chat #${id} забыт. При следующем сообщении пройдёт регистрацию заново.`);
      console.log(`admin forgot chat_id=${id}`);
    }),
  ],
});
