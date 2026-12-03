// Admin's buttons under an access request: approve / decline / block.
import { parseIntPy } from '../../core/text.ts';
import * as categories from '../../storage/categories.ts';
import * as chats from '../../storage/chats.ts';
import { answerCallback, editText } from '../context.ts';
import { htmlText } from '../html.ts';
import { clearForChat, publishForChat } from '../menu.ts';
import { dataStartsWith, router } from '../router.ts';
import { START_TEXT } from '../texts.ts';

export const authRouter = router({
  callbacks: [
    async (ctx, cb) => {
      if (!dataStartsWith(cb, 'auth:')) return false;
      const parts = cb.data!.split(':');
      if (parts.length < 3) {
        await answerCallback(ctx, cb, 'Invalid callback data', true);
        return true;
      }
      const action = parts[1]!;
      const idText = parts.slice(2).join(':');
      const target = parseIntPy(idText);
      if (target === null) {
        await answerCallback(ctx, cb, 'Invalid chat id', true);
        return true;
      }
      if ((action === 'decline' || action === 'block') && target === ctx.adminId) {
        await answerCallback(ctx, cb, 'Нельзя заблокировать или забыть свой админ-чат.', true);
        return true;
      }

      let suffix: string;
      if (action === 'approve') {
        const chat = await chats.setStatus(ctx.db, target, 'active', ctx.now);
        if (!chat) {
          await answerCallback(ctx, cb, `Chat ${target} not found`, true);
          return true;
        }
        const inserted = await categories.seedForChat(ctx.db, chat.id, ctx.now);
        if (inserted) console.log(`seeded ${inserted} default categories for chat_id=${target}`);
        await publishForChat(ctx.api, ctx.db, chat, ctx.adminId);
        try {
          await ctx.api.sendMessage(target, START_TEXT, { disable_notification: false });
        } catch (e) {
          console.error(`failed to notify approved chat ${target}: ${e}`);
        }
        suffix = '✅ approved';
      } else if (action === 'decline') {
        if (!(await chats.deleteByTgId(ctx.db, target))) {
          await answerCallback(ctx, cb, `Chat ${target} not found`, true);
          return true;
        }
        await clearForChat(ctx.api, target);
        suffix = '🚫 declined (forgotten)';
      } else if (action === 'block') {
        if (!(await chats.setStatus(ctx.db, target, 'blocked', ctx.now))) {
          await answerCallback(ctx, cb, `Chat ${target} not found`, true);
          return true;
        }
        await clearForChat(ctx.api, target);
        suffix = '⛔ blocked';
      } else {
        await answerCallback(ctx, cb, `Unknown action: ${action}`, true);
        return true;
      }

      const msg = cb.message;
      if (msg) {
        try {
          const original = 'text' in msg && msg.text !== undefined ? htmlText(msg.text, msg.entities) : '';
          await editText(ctx, msg, `${original}\n\n— resolved: ${suffix}`, null, true);
        } catch (e) {
          console.error(`failed to edit admin DM after ${action}: ${e}`);
        }
      }
      await answerCallback(ctx, cb, `${action}: ${target}`);
      console.log(`auth action=${action} target_chat_id=${target} admin_id=${ctx.adminId}`);
      return true;
    },
  ],
});
