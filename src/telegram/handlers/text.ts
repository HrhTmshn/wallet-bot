// Messages outside any dialog: replies to the bot's prompts first, then the AI intake.
import type { Message } from '@grammyjs/types';
import { pyLen } from '../../core/num.ts';
import { strip } from '../../core/text.ts';
import { type Ctx, reply } from '../context.ts';
import { inState, router } from '../router.ts';
import { handleFindReply } from './find.ts';
import { handleCategoryReply, MAX_INPUT_CHARS, onPdf, onPhoto, onPreviewCallback, onVoice, runIntake } from './intake.ts';
import { handleTxEditReply } from './txEdit.ts';

async function handleReply(ctx: Ctx, msg: Message, text: string): Promise<boolean> {
  return (
    (await handleTxEditReply(ctx, msg, text)) ||
    (await handleCategoryReply(ctx, msg, text)) ||
    (await handleFindReply(ctx, msg, text))
  );
}

export const textRouter = router({
  messages: [
    async (ctx, msg) => {
      if (!msg.text || msg.text.startsWith('/') || !(await inState(ctx, null))) return false;
      const text = strip(msg.text);
      if (!text || (await handleReply(ctx, msg, text))) return true;
      if (pyLen(text) > MAX_INPUT_CHARS) {
        await reply(ctx, msg, `Слишком длинно (${pyLen(text)} симв.). Опиши покупки покороче.`);
        return true;
      }
      await runIntake(ctx, msg, text, 'text');
      return true;
    },
    async (ctx, msg) => {
      if (!msg.voice || !(await inState(ctx, null))) return false;
      await onVoice(ctx, msg, (transcript) => handleReply(ctx, msg, transcript));
      return true;
    },
    async (ctx, msg) => {
      if (!msg.photo || !(await inState(ctx, null))) return false;
      await onPhoto(ctx, msg);
      return true;
    },
    async (ctx, msg) => {
      if (msg.document?.mime_type !== 'application/pdf' || !(await inState(ctx, null))) return false;
      await onPdf(ctx, msg);
      return true;
    },
  ],
  callbacks: [onPreviewCallback],
});
