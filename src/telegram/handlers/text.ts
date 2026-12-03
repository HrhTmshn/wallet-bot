// Free text outside of any dialog: replies to the bot's prompts first, then the AI intake.
import type { Message } from '@grammyjs/types';
import { strip } from '../../core/text.ts';
import type { Ctx } from '../context.ts';
import { inState, router } from '../router.ts';
import { handleTxEditReply } from './txEdit.ts';

// The AI part (new-category replies, /find replies, recognising transactions)
// plugs in here.
export type FreeTextHandler = (ctx: Ctx, msg: Message, text: string) => Promise<void>;

export function textRouter(onFreeText: FreeTextHandler) {
  return router({
    messages: [
      async (ctx, msg) => {
        if (!msg.text || msg.text.startsWith('/') || !(await inState(ctx, null))) return false;
        const text = strip(msg.text);
        if (!text) return true;
        if (await handleTxEditReply(ctx, msg, text)) return true;
        await onFreeText(ctx, msg, text);
        return true;
      },
    ],
  });
}
