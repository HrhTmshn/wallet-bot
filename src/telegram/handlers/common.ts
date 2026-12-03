import { answer, matchCommand } from '../context.ts';
import { router } from '../router.ts';
import { HELP_TEXT, START_TEXT } from '../texts.ts';

// Registered last: anything that starts with "/" and nobody handled.
export const commonRouter = router({
  messages: [
    async (ctx, msg) => {
      if (!(await matchCommand(ctx, msg, 'start'))) return false;
      await answer(ctx, msg, START_TEXT);
      return true;
    },
    async (ctx, msg) => {
      if (!(await matchCommand(ctx, msg, 'help'))) return false;
      await answer(ctx, msg, HELP_TEXT, { parse_mode: 'HTML' });
      return true;
    },
    async (ctx, msg) => {
      if (!msg.text || !msg.text.startsWith('/')) return false;
      await answer(ctx, msg, 'Не знаю такую команду. /help — список команд.');
      console.log(`unknown command chat_id=${msg.chat.id} text=${JSON.stringify(msg.text.slice(0, 80))}`);
      return true;
    },
  ],
});
