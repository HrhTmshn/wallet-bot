import type { Update } from '@grammyjs/types';
import { deadlineBudget, type Budget } from './ai/errors.ts';
import { geminiHttpGenerate } from './ai/gemini.ts';
import { groqHttpChat, groqHttpTranscribe } from './ai/groq.ts';
import { type Ai, DownAlerts, makeAi } from './ai/index.ts';
import type { Env } from './env.ts';
import { guardedRenderer } from './reports/render.ts';
import { drawPng } from './reports/resvg.ts';
import { cleanup, runTick } from './reports/scheduler.ts';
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

// Work on an update may go on this long after Telegram got its "ok" (the Worker gets ~30 s).
const UPDATE_BUDGET_MS = 25_000;

export function makeAiFor(env: Env, api: Api, budget: Budget): Ai {
  const adminId = Number(env.TELEGRAM_ADMIN_ID);
  const alerts = new DownAlerts(env.DB, env.TZ, Date.now, (text) => api.sendMessage(adminId, text));
  return makeAi(
    {
      groqChat: groqHttpChat(env.GROQ_API_KEY, budget),
      groqTranscribe: groqHttpTranscribe(env.GROQ_API_KEY, budget),
      geminiGenerate: geminiHttpGenerate(env.GOOGLE_AI_STUDIO_API_KEY, budget),
    },
    budget,
    alerts,
  );
}

export const newSid = () => crypto.randomUUID().replace(/-/g, '').slice(0, 10);

async function processUpdate(env: Env, update: Update, started: number): Promise<void> {
  const api = makeApi(env);
  try {
    await handleUpdate(
      {
        db: env.DB,
        api,
        adminId: Number(env.TELEGRAM_ADMIN_ID),
        now: started,
        ai: makeAiFor(env, api, deadlineBudget(started + UPDATE_BUDGET_MS)),
        charts: guardedRenderer(env.DB, Date.now, drawPng),
        newSid,
      },
      update,
    );
  } catch (e) {
    // Like the old polling loop: log it and move on.
    console.error(`update ${update.update_id} failed:`, e);
  }
}

async function onWebhook(req: Request, env: Env, ctx: ExecutionContext): Promise<Response> {
  const started = Date.now();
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
  // Answer Telegram at once and handle the update in the background, so slow AI
  // calls don't make Telegram resend it.
  ctx.waitUntil(processUpdate(env, update, started));
  return new Response('ok');
}

export default {
  async fetch(req: Request, env: Env, ctx: ExecutionContext): Promise<Response> {
    const url = new URL(req.url);
    if (req.method === 'POST' && url.pathname === '/tg/webhook') return onWebhook(req, env, ctx);
    return new Response('not found', { status: 404 });
  },
  // Every minute: auto-reports that are due; once an hour also old previews/searches.
  async scheduled(controller: ScheduledController, env: Env): Promise<void> {
    const now = controller.scheduledTime;
    const api = makeApi(env);
    try {
      await runTick({
        db: env.DB,
        api,
        ai: makeAiFor(env, api, deadlineBudget(Date.now() + UPDATE_BUDGET_MS)),
        charts: guardedRenderer(env.DB, Date.now, drawPng),
        now,
      });
      if (new Date(now).getUTCMinutes() === 0) await cleanup(env.DB, now);
    } catch (e) {
      console.error('scheduled run failed:', e);
    }
  },
} satisfies ExportedHandler<Env>;
