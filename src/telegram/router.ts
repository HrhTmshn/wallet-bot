import type { CallbackQuery, Message } from '@grammyjs/types';
import type { Ctx } from './context.ts';

// A route checks its filters and, if they pass, handles the event and returns
// true. The first route that returns true stops the search (as in aiogram).
export type MessageRoute = (ctx: Ctx, msg: Message) => Promise<boolean>;
export type CallbackRoute = (ctx: Ctx, cb: CallbackQuery) => Promise<boolean>;

export interface Router {
  messages: MessageRoute[];
  callbacks: CallbackRoute[];
}

export function router(parts: Partial<Router>): Router {
  return { messages: parts.messages ?? [], callbacks: parts.callbacks ?? [] };
}

export async function inState(ctx: Ctx, state: string | null): Promise<boolean> {
  return (await ctx.fsm.getState()) === state;
}

export function dataStartsWith(cb: CallbackQuery, prefix: string): boolean {
  return typeof cb.data === 'string' && cb.data.startsWith(prefix);
}
