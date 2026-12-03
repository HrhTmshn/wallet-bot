// /find: the bot asks what to look for; the reply is handled with the AI layer.
import * as searches from '../../storage/searches.ts';
import { answer, matchCommand } from '../context.ts';
import { router } from '../router.ts';

export const FIND_PROMPT =
  '🔎 Сообщи, что искать — ответь (reply) на это сообщение текстом или голосом.\n' +
  'Например: «расходы на сигареты за месяц», «всё дешевле 50», «долг другу».';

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
