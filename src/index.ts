import type { Update } from '@grammyjs/types';
import type { Env } from './env.ts';
import * as chats from './storage/chats.ts';
import { Api, HttpTransport } from './telegram/api.ts';
import { handleUpdate } from './telegram/bot.ts';

// Telegram sends webhooks only from these ranges.
const TELEGRAM_NETS: [number, number][] = [
  [ipv4('149.154.160.0'), 20],
  [ipv4('91.108.4.0'), 22],
];

function ipv4(ip: string): number {
  const parts = ip.split('.').map(Number);
  if (parts.length !== 4 || parts.some((p) => !Number.isInteger(p) || p < 0 || p > 255)) return -1;
  return ((parts[0]! << 24) | (parts[1]! << 16) | (parts[2]! << 8) | parts[3]!) >>> 0;
}

export function fromTelegram(ip: string | null): boolean {
  if (!ip) return false;
  const n = ipv4(ip);
  if (n < 0) return false;
  return TELEGRAM_NETS.some(([net, bits]) => n >>> (32 - bits) === net >>> (32 - bits));
}

export function safeEqual(a: string, b: string): boolean {
  const x = new TextEncoder().encode(a);
  const y = new TextEncoder().encode(b);
  let diff = x.length ^ y.length;
  for (let i = 0; i < Math.max(x.length, y.length); i++) diff |= (x[i] ?? 0) ^ (y[i] ?? 0);
  return diff === 0;
}

export function makeApi(env: Env): Api {
  return new Api(new HttpTransport(env.TELEGRAM_BOT_TOKEN), async (telegramChatId) => {
    const chat = await chats.getByTgId(env.DB, telegramChatId);
    return Boolean(chat && chat.status === 'active' && chat.silent);
  });
}

async function onWebhook(req: Request, env: Env): Promise<Response> {
  const secret = req.headers.get('X-Telegram-Bot-Api-Secret-Token') ?? '';
  if (!safeEqual(secret, env.TG_WEBHOOK_SECRET) || (env.CHECK_TELEGRAM_IP !== 'off' && !fromTelegram(req.headers.get('CF-Connecting-IP')))) {
    return new Response('forbidden', { status: 403 });
  }
  let update: Update;
  try {
    update = (await req.json()) as Update;
  } catch {
    return new Response('bad request', { status: 400 });
  }
  try {
    await handleUpdate(
      {
        db: env.DB,
        api: makeApi(env),
        adminId: Number(env.TELEGRAM_ADMIN_ID),
        now: Date.now(),
        onFreeText: async () => {},
      },
      update,
    );
  } catch (e) {
    // Like the old polling loop: log it and move on, so Telegram doesn't resend the update.
    console.error(`update ${update.update_id} failed:`, e);
  }
  return new Response('ok');
}

export default {
  async fetch(req: Request, env: Env): Promise<Response> {
    const url = new URL(req.url);
    if (req.method === 'POST' && url.pathname === '/tg/webhook') return onWebhook(req, env);
    return new Response('not found', { status: 404 });
  },
  async scheduled(_controller: ScheduledController, _env: Env, _ctx: ExecutionContext): Promise<void> {},
} satisfies ExportedHandler<Env>;
