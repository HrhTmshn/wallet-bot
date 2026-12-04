# Wallet Telegram Bot

A Telegram bot for tracking personal and family budgets. Understands free-form text ("got salary 22000 grn", "bought bread for 40 grn"), voice messages, and receipt photos/PDFs. Runs on Cloudflare Workers (free plan) with a D1 database.

## Important Notes

> ⚠️ Disclaimer: This project is for personal home use.
> - Designed for a single household — the admin manually whitelists every chat from a Telegram DM. There is no public sign-up flow.
> - Each Telegram chat (private OR group) is an independent budget. A group containing the bot is a shared budget for that group; private chats are personal. There is no cross-chat sharing or "user wallet" hierarchy — if you and your family want a shared budget, you add the bot to a group together.
> - All AI processing (Whisper STT, gpt-oss text intent, Gemini receipt parsing) goes through external APIs (GROQ + Google AI Studio). Voice clips, message text, and receipt images are sent to them. Acceptable for personal/family use, not intended for sensitive third-party data.
> - The bot must have **privacy mode disabled** in `@BotFather` (`/setprivacy` → Disable). Otherwise in groups it only sees messages starting with a command, and free-text transactions like "bought milk 76 grn" are invisible to it.

#### Stack:

- [TypeScript](https://www.typescriptlang.org/) on [Cloudflare Workers](https://developers.cloudflare.com/workers/) — webhook for Telegram updates, Cron Trigger for scheduled reports
- [Cloudflare D1](https://developers.cloudflare.com/d1/) — SQLite database, schema in `migrations/`
- Telegram Bot API through a small own client (`src/telegram/`), types from [`@grammyjs/types`](https://www.npmjs.com/package/@grammyjs/types)
- [GROQ](https://groq.com/) — Whisper Large v3 for voice transcription, gpt-oss-120b for text intent extraction
- [Google AI Studio (Gemini)](https://aistudio.google.com/) — Gemini 2.5 Flash as text-intent fallback and for receipt photo/PDF parsing
- [resvg-wasm](https://github.com/yisibl/resvg-js) + [Noto Sans](https://fonts.google.com/noto) — charts drawn as SVG and rendered to PNG inside the Worker
- [Wrangler](https://developers.cloudflare.com/workers/wrangler/) — local run and deploy
- [Vitest](https://vitest.dev/) with the Cloudflare Workers pool — tests against a real local D1, run by GitHub Actions on every push

## Commands

Typing `/` in an approved chat shows the command menu with short descriptions; the order can be changed per chat with `/commands`.

Recording:
- Free-form text (`bought milk 76 grn`), voice, or a receipt photo/PDF — AI extracts the transaction(s) → preview with confirm / cancel buttons. Several operations in one message are fine.
- `/add` — manual flow if you'd rather pick category and amount yourself (`kind → category → amount → confirm`).
- `/cancel` — exits any active dialog and clears state.

Viewing and editing:
- `/transactions` — recent transactions, 10 per page. Tap a row to change its date, amount, category, note or kind, or delete it.
- `/find` — search transactions in plain words ("cigarettes this month", "everything under 50"). Results open in the same list as `/transactions`.

Reports:
- `/balance` — the current budget cycle: what's available, what's spent, what's left for today.
- `/day`, `/week`, `/month` — reports for the period. `/month` covers the whole cycle (income / expenses / savings).
- `/savings` — the savings jar on its own.
- `/chart [day|week|month] [N]` — two charts (expense breakdown, daily plan vs actual) plus a short AI read on where the money went. `N` goes back in time: `/chart month 1` is the previous cycle.

Settings:
- `/settings` — one panel with buttons for every chat setting: silent mode, hidden amounts, hidden savings, chart theme, scheduled reports, pay day, daily plan cap, categories and command order.
- `/categories` — rename a category or delete an empty one.
- `/setpayday <N>` — salary day (1–31). The budget cycle then runs pay day to pay day instead of the calendar month; `/setpayday off` returns to calendar months.
- `/maxplan <N>` — cap on the daily plan; `/maxplan off` removes it.
- `/hide`, `/silent`, `/hidesavings`, `/charttheme`, `/autoreport` — the same settings as `/settings`, as commands.
- `/help` — the full command list with explanations.

In the admin's private chat:
- `/chats` — list of all known chats with status indicators.
- `/block <chat_id>` / `/unblock <chat_id>` — block or unblock a specific chat.
- `/forget <chat_id>` — remove a chat from the database.

## Architecture

- **Webhook**: Telegram sends every update to `POST /tg/webhook`. The Worker answers 403 unless the request has the right `X-Telegram-Bot-Api-Secret-Token` header and comes from Telegram's IP ranges. A valid update gets 200 at once and is handled in the background (`waitUntil`), with a 25 s time budget for AI calls.
- **Chat as tenant**: the primary key for every budget is `telegram_chat_id`. Private chat = one budget, group chat = a separate independent budget. The bot never tries to roll up data across chats. Authorization is per-chat, not per-user.
- **Dialog state in the database**: multi-step dialogs (`/add`, editing a transaction, settings input) keep their state in the D1 table `fsm_state`, because a Worker keeps nothing in memory between requests.
- **AI failures**: GROQ is the primary text provider with Gemini as fallback. Transient errors (overload, rate limit, network) are retried with 3 / 5 / 7 second pauses before the user is asked to try again. If a service fails for good (model removed, key rejected), the admin gets a DM about it at most once a day.
- **Perpetual wallet**: the wallet balance is the sum of everything ever recorded (income − expenses − savings + savings withdrawals), so whatever is left at the end of a cycle carries over by itself. Savings are tracked as a separate jar and never count as spendable money.
- **Confirm before commit**: anything the bot extracts from voice, free text or a receipt is shown back as a preview with inline buttons. Nothing is written to the database until the user confirms — the AI is treated as suggesting, not deciding.
- **Budget cycle vs calendar month**: each chat can set a `pay_day` (e.g. `15` if salary lands by the 15th). All budget math then runs over the salary-to-salary cycle, not the calendar month. `pay_day = NULL` falls back to the calendar month.
- **One-off (lump-sum) expenses**: irregular large purchases — clothing, gadgets, repair, travel, instruments — get flagged `is_lump_sum=true` by the AI (and toggled by the user with an inline `🔁` button). Lump expenses don't trip the daily-spend warning; instead their amount is amortized across the remaining days of the cycle (target/day shrinks accordingly).
- **Daily warning**: the AI/manual preview shows `⚠ Превышение` if the new expense pushes today's non-lump total over `target/day`. `/balance` and `/day` also include a permanent "📍 Сегодня" block showing today's position against the daily plan.
- **Scheduled reports**: a Cron Trigger runs every minute and sends the reports that are due, each chat in its own timezone. At most one report per run, to stay within the free plan's limit of 50 database queries per run.
- **Charts with a fallback**: if a chart can't be drawn, the report is sent as a text breakdown instead. If the Worker was stopped in the middle of drawing (CPU limit), reports use text for the next 24 hours.
- **Logs**: Workers Logs (`npx wrangler tail` for a live view). Key events are logged as one line each: `ai-tx created …`, `tx edited …`, `tx deleted …`.

## Local Developing

All commands run from the project root. Locally the bot uses a separate test bot (from `@BotFather`) and a local D1 database; nothing touches production.

1. Install dependencies (Node.js 24):
   ```bash
   npm install
   ```

2. Copy `.dev.vars.example` to `.dev.vars` and fill in the values:
   - `TELEGRAM_BOT_TOKEN` — token of your **test** bot, from [@BotFather](https://t.me/BotFather)
   - `TELEGRAM_ADMIN_ID` — your numeric Telegram user id ([@userinfobot](https://t.me/userinfobot) returns it)
   - `GROQ_API_KEY` — https://console.groq.com/keys
   - `GOOGLE_AI_STUDIO_API_KEY` — https://aistudio.google.com/app/apikey
   - `TG_WEBHOOK_SECRET` — any long random string

3. Create the local database:
   ```bash
   npx wrangler d1 migrations apply wallet --local
   ```

4. Start the Worker and, in a second terminal, the poller. The poller pulls updates for the test bot from Telegram, forwards them to the local webhook, and fires the scheduled-reports handler once a minute:
   ```bash
   npm run dev
   npm run dev:poller
   ```

5. Run the type check and the tests:
   ```bash
   npm run check
   npm test
   ```

## Deploying

1. Log in to Cloudflare (`npx wrangler login`) or set `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID`.

2. Create the database, put its id into `wrangler.jsonc` (`database_id`) and apply the migrations:
   ```bash
   npx wrangler d1 create wallet
   npx wrangler d1 migrations apply wallet --remote
   ```

3. Set the secrets (same names as in `.dev.vars`, without `CHECK_TELEGRAM_IP`; `TELEGRAM_BOT_TOKEN` is the production bot here):
   ```bash
   npx wrangler secret put TELEGRAM_BOT_TOKEN
   npx wrangler secret put TELEGRAM_ADMIN_ID
   npx wrangler secret put GROQ_API_KEY
   npx wrangler secret put GOOGLE_AI_STUDIO_API_KEY
   npx wrangler secret put TG_WEBHOOK_SECRET
   ```

4. Deploy:
   ```bash
   npm run deploy
   ```

5. Point the bot at the Worker (once):
   ```bash
   curl "https://api.telegram.org/bot<TOKEN>/setWebhook" \
     -d url="https://<worker-url>/tg/webhook" \
     -d secret_token="<TG_WEBHOOK_SECRET>" \
     -d allowed_updates='["message","callback_query"]'
   ```

## Backups

- D1 keeps its own point-in-time history for 7 days on the free plan (Time Travel): `npx wrangler d1 time-travel restore wallet --timestamp <time>`.
- For a copy of your own, export the database to a file and keep it outside the repo:
  ```bash
  npx wrangler d1 export wallet --remote --output wallet-backup.sql
  ```
  The database may not answer while the export runs, so run it when nobody is using the bot.

## License

See the [LICENSE](./LICENSE) file.
