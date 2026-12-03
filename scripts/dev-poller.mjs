// Local development: the Worker runs under `npm run dev`, this script pulls
// updates for the dev bot with getUpdates and posts them to the local webhook,
// and fires the cron handler once a minute. Reads TELEGRAM_BOT_TOKEN and
// TG_WEBHOOK_SECRET from .dev.vars. Usage: node scripts/dev-poller.mjs
import { readFileSync } from 'node:fs';

const vars = Object.fromEntries(
  readFileSync(new URL('../.dev.vars', import.meta.url), 'utf8')
    .split(/\r?\n/)
    .filter((line) => line && !line.startsWith('#') && line.includes('='))
    .map((line) => [line.slice(0, line.indexOf('=')).trim(), line.slice(line.indexOf('=') + 1).trim()]),
);
const TOKEN = vars.TELEGRAM_BOT_TOKEN;
const SECRET = vars.TG_WEBHOOK_SECRET;
const LOCAL = process.env.LOCAL_URL ?? 'http://127.0.0.1:8787';
if (!TOKEN || !SECRET) throw new Error('.dev.vars needs TELEGRAM_BOT_TOKEN and TG_WEBHOOK_SECRET');

const log = (...args) => console.log(new Date().toISOString().slice(11, 19), ...args);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function tg(method, params = {}) {
  const res = await fetch(`https://api.telegram.org/bot${TOKEN}/${method}`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(params),
  });
  const body = await res.json();
  if (!body.ok) throw new Error(`${method}: ${body.error_code} ${body.description}`);
  return body.result;
}

function describe(u) {
  const m = u.message ?? u.edited_message;
  if (m) {
    const what = m.text?.startsWith('/') ? m.text.split(/\s/)[0]
      : m.text !== undefined ? 'text' : m.voice ? 'voice' : m.photo ? 'photo' : m.document ? 'document' : 'other';
    return `message ${what} chat=${m.chat.id}`;
  }
  if (u.callback_query) return `callback ${u.callback_query.data}`;
  return Object.keys(u).filter((k) => k !== 'update_id').join(',');
}

async function deliver(u) {
  for (;;) {
    try {
      const res = await fetch(`${LOCAL}/tg/webhook`, {
        method: 'POST',
        headers: { 'content-type': 'application/json', 'X-Telegram-Bot-Api-Secret-Token': SECRET },
        body: JSON.stringify(u),
      });
      log(`update ${u.update_id} ${describe(u)} -> ${res.status}`);
      return;
    } catch (e) {
      log(`local worker not reachable (${e.cause?.code ?? e.message}), retrying`);
      await sleep(2000);
    }
  }
}

async function cronLoop() {
  for (;;) {
    await sleep(60_000 - (Date.now() % 60_000) + 500);
    const minute = Math.floor(Date.now() / 60_000) * 60_000;
    try {
      const res = await fetch(`${LOCAL}/__scheduled?cron=*+*+*+*+*&time=${minute}`);
      if (!res.ok) log(`cron -> ${res.status}`);
    } catch (e) {
      log(`cron: local worker not reachable (${e.cause?.code ?? e.message})`);
    }
  }
}

async function main() {
  const info = await tg('getWebhookInfo');
  if (info.url) throw new Error('this bot has a webhook set; getUpdates would fail. Stopping.');
  const me = await tg('getMe');
  // Updates that piled up while nothing was running are old: skip them.
  const stale = await tg('getUpdates', { timeout: 0 });
  let offset = stale.length ? stale.at(-1).update_id + 1 : 0;
  log(`polling @${me.username}, skipped ${stale.length} old updates`);
  cronLoop();
  for (;;) {
    let updates;
    try {
      updates = await tg('getUpdates', { offset, timeout: 25 });
    } catch (e) {
      log(`getUpdates failed: ${e.message}`);
      await sleep(3000);
      continue;
    }
    for (const u of updates) {
      await deliver(u);
      offset = u.update_id + 1;
    }
  }
}

main().catch((e) => {
  console.error(e.message);
  process.exit(1);
});
