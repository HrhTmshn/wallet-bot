# Changelog

## [v_1.0.0] - 2026-12-04
### Changed
- The bot moved from a home Windows PC to Cloudflare Workers (free plan) and was rewritten in TypeScript. For users nothing changes: same commands, texts, buttons, AI, charts, auto-reports and data.
- Telegram updates now arrive by webhook (`POST /tg/webhook`) instead of long polling. The endpoint answers 403 unless the request carries the secret header and comes from Telegram's IP ranges. The update is handled after the 200 answer, with a 25 s budget for AI calls and retries.
- Database: SQLite file → Cloudflare D1, same schema (migrations `0001`–`0015` carried over). New tables: `fsm_state` (dialog state, was in process memory), `ai_down_alerts` (once-a-day admin alert, survived only until restart), `chart_guard` (see below).
- Auto-reports: the 60 s loop became a Cron Trigger running every minute, with the same schedule rules. At most one report is sent per run (free-plan limit of 50 database queries per run).
- Charts: Pillow → SVG rendered to PNG with `resvg` (Noto Sans fonts). If drawing fails, the report falls back to the text breakdown; if the Worker was stopped while drawing, all reports use text for the next 24 hours.
- AI: the GROQ and google-genai SDKs replaced with plain `fetch` calls (same models, prompts, fallback and 3 / 5 / 7 s retries).
- Confirming a receipt writes all items in one batch (was three queries per item).
- Logs: the log file became Workers Logs; the same lines are written (`ai-tx created …`, `tx edited …`, `tx deleted …`).
- CI: `ruff` + `pytest` on Windows → `tsc` + `vitest` on Ubuntu. 528 tests; they run against a local D1 with all migrations.
- Local development: `npm run dev` (wrangler) + `npm run dev:poller`, which pulls updates for a test bot and forwards them to the local webhook. Settings in `.dev.vars` (see `.dev.vars.example`).

### Removed
- The Python bot: tray icon, PyInstaller build, DPAPI-encrypted `.env`, `pyproject.toml`, `requirements.txt`. The last Python version is tag `v_0.34.0`.

### How it was checked
Byte-for-byte comparison with the Python bot: every report text on a copy of the real database at many points in time (DST and month edges included), recorded conversations with the real aiogram bot (every Bot API call and the database after each step), chart data and AI prompts. Then a smoke test on a test bot and a switch-over with the production data imported unchanged.

### Why this release
The PC the bot ran on is no longer available. Cloudflare's free plan runs the bot 24/7 with no machine to keep on.

## [v_0.34.0] - 2026-12-03
### Added
- Admin alert when an AI service fails for good (model removed, key rejected, no access — HTTP 401/403/404, plus Gemini's 400 "API key not valid"). At most once a day per service, sent only to the admin's DM; user chats see nothing new. Transient failures (429, 5xx, network drops) never trigger it. New error type `AIProviderDown` (a subclass of `AIProviderError`, so the fallback to the backup service works as before), the `Watched` proxy + `DownAlerts` in `ai/health.py`, wired in `__main__.py` for every AI service (GROQ text/voice, Gemini text/receipts).
- Manual edits made through `/transactions` are now logged: `tx edited id=… <field>: old -> new` (amount, kind, date, category). Previously only deletions were logged, so when reconciling against the real wallet there was no way to tell what had been changed.

### Changed
- Retries on transient failures: Gemini (text, search, advice, receipts) and voice transcription (GROQ Whisper) now retry 3 times with 3, 5 and 7 second pauses on overload (503 "high demand"), rate limits (429) and network errors; the user only sees «Попробуй через минуту» once all retries have failed. Hard failures (401/403/404) are not retried. Shared `with_retries()` in `ai/retry.py`; all Gemini calls go through one `generate()` in `gemini_provider.py` (four copies of the error handling folded into one). The Whisper client's own SDK retries are turned off (`max_retries=0`) so only this schedule applies.
- GROQ text model `llama-3.3-70b-versatile` → `openai/gpt-oss-120b`. Llama was retired from GROQ on 2026-08-16; since then every request failed with 404 and fell back to Gemini (and when Gemini was overloaded, auto-reports arrived without the AI advice). gpt-oss is a reasoning model: `reasoning_effort="low"` (to save the daily token budget) and `include_reasoning=False` (the reasoning doesn't end up in the response). README and `.env.example` updated.
- CHANGELOG entries v_0.25.0–v_0.33.0 translated to English to match the rest of the file.
- Code comments and docstrings translated to English (118 places in 28 files) to match the rest of the codebase; no code changes. Bot UI strings and AI prompts stay in Russian.
- README brought up to date: the full command list (it stopped at `/setpayday`), receipt parsing no longer marked as planned, AI failure handling, the perpetual wallet, how to run tests and lint.
- Version numbers in `pyproject.toml` and `wallet/__init__.py` now match the release tag (they were stuck at `0.0.1` / `0.14.1`).

### Fixed
- An access request from a new chat never reached the admin if the chat title or the user's name contained `<` or `&` (the HTML markup broke and Telegram rejected the message). Title and name are now escaped.
- Receipts with a wrong date (a till with a bad clock printed 2018) dropped out of the day/month reports. A receipt date older than 31 days or in the future is now replaced with the current time.
- The AI could file a transaction under a category of another kind (an expense under the income category «Подарки», an expense under «Накопления»). Such a category is now swapped already in the preview for «Прочее» of the right kind (or the first category of that kind); it can be changed with the 📂 button as usual.
- Gemini network errors (e.g. DNS when the internet drops) weren't treated as transient and escaped unhandled (that's how auto-reports failed in prod). They are now transient failures with retries.
- 303 → 323 tests (`test_ai_health.py`, `test_intake_guards.py`, `test_auth_service.py`, `test_gemini_retry.py`, plus a retry test in `test_whisper_provider.py`).

### Why this release
A review of six months of prod (log + database). The balance math checked out: amounts in the database match what was recognized, so the reconciliation gaps are not a counting error. But it turned out the main AI model had quietly died in August and nobody noticed — hence the admin alert.

## [v_0.33.0] - 2026-07-05
### Added
- GitHub Actions CI (`.github/workflows/ci.yml`): runs `ruff check` and `pytest` on every push to `main` and on pull requests (`windows-latest`, Python 3.13).
- ruff linter: `[tool.ruff]` config in `pyproject.toml` (line-length 120, rules E/F/I; E501 disabled for `ai/prompts.py`, which holds long prompt lines). `ruff` added to the dev dependencies.

### Changed
- Cleanup for ruff (bot behaviour unchanged): imports sorted, an unused import in `charts.py` removed, a lambda replaced with a `def`, long lines in `tx_edit.py` wrapped, unused variable bindings dropped from tests (calls with side effects kept). All 302 tests still green.

### Why this release
Getting the repository ready to go public: a green CI and a clean lint as a visible quality signal, plus protection against regressions in future changes.

## [v_0.32.0] - 2026-06-21
### Added
- `/settings` became the hub for all chat settings: the panel gains **Payday** and **Daily plan cap** (button → reply with the value, or `off`; the current value is shown both in the panel body and in the prompt when changing it), plus **📂 Категории** and **📋 Порядок команд** buttons (they open the existing UIs). The cap amount in the panel is spoilered when `/hide on`.

### Changed
- Panel buttons laid out in 2 columns for the short settings (toggles, payday/cap, categories/command order) — the panel is more compact (8 rows instead of 12) and the header with the current values no longer scrolls out of view. Auto-reports stay one per row (long labels).
- `/start` had already dropped `/categories` and `/setpayday` (v_0.30.0); they are now reachable as buttons in `/settings`. The `/setpayday`, `/maxplan` and `/categories` commands keep working directly. The `/settings` description in `/help` updated.
- New FSM states `Settings.waiting_payday` / `waiting_maxplan` (the reply input is caught by the router before the AI intake); the shared panel render moved into `_rerender_panel`. Validation matches the commands: day 1–31, cap > 0. No migration. 300 → 302 tests.

### Why this release
From the roadmap (an idea from smoke testing): `/setpayday` and `/maxplan` are chat settings and `/categories` is management, so it makes sense to gather them in the same `/settings` panel as the other toggles instead of remembering separate commands.

## [v_0.31.0] - 2026-06-21
### Fixed
- Slash-command suggestions are no longer visible before the admin approves a chat. Previously the bot published a global menu (`BotCommandScopeDefault`) at startup, which Telegram showed to every chat, including not-yet-approved ones — a new user saw the command list with descriptions before approval. The global menu is no longer published (and a stale one is removed at startup); a chat gets its menu only after approval.

### Changed
- Publishing/clearing the slash menu is centralized in `telegram/menu.py` (`publish_for_chat` / `clear_for_chat` / `effective_order`). Tied to the chat lifecycle: approve and `/unblock` publish the chat's menu; decline, block and `/forget` clear it; at startup the bot removes the global menu and backfills chat-scoped menus for all active chats.
- Resetting the order in `/commands` now **re-publishes** the default order (previously, for a regular chat it called `deleteMyCommands`, relying on the global default — without it the menu would vanish entirely). `command_order.py` switched to the shared `menu.py`; the duplicated publishing logic removed.
- The startup backfill tolerates unreachable chats (the user deleted the chat / never started the bot): a per-chat error is logged as a short warning and doesn't stop the rest.
- 2 new tests in `test_menu.py` (effective_order: default vs saved custom). 298 → 300.

### Why this release
Found during smoke testing: a "forgotten" chat that sent `/start` again could see the command menu before approval. The menu is now tied to the chat's status so the bot's features aren't exposed to unapproved chats.

## [v_0.30.0] - 2026-06-20
### Added
- `/commands` — manual ordering of the commands in the `/` suggestions. A list of commands in their current order (tap opens a card); the card has «⬆ Выше» / «⬇ Ниже» (swap with the neighbour), «✏ Задать номер» (reply with an integer to move it to that position; an out-of-range number simply snaps to the edge, no validation) and «↩ Сбросить» back to the default. The order is stored per chat (migration `015_command_order.sql`, table `command_order`); on change the bot re-publishes the chat-scoped menu via `setMyCommands`.
- In the admin chat `/commands` also lists the admin commands — they can be ranked alongside the user ones (e.g. `/chats` first). Regular chats see only the user commands.
- The UI is also reachable from a «📋 Порядок команд» button in the `/settings` panel. `/commands` added to the command catalog (visible in the `/` menu itself) and to `/help`.

### Changed
- The command catalog (`telegram/commands.py`) now accounts for the admin set: `default_order/normalize/menu_for/move_up/move_down/set_rank` take `is_admin`, so the `/commands` list and the published menu always agree. A reset in the admin chat keeps the admin commands (re-publish); in a regular chat it clears the chat-scoped menu (`deleteMyCommands`, falling back to the default).
- `/start`: the `/categories` and `/setpayday` lines removed (unnecessary in the greeting; available in `/help` and by typing). The commands themselves are untouched.
- The reply with a number is caught by the `CommandOrder.waiting_number` FSM (router included before `text`/`common`, so the number doesn't go to the AI intake). 296 → 298 tests (`test_command_order.py`).

### Why this release
From the roadmap (a rethought "Tier 2"): give manual control over the order of the `/` menu without automatic promotion by usage frequency. Following smoke-test feedback, the admin can also rank the admin commands — admin work mostly happens in the admin chat, so having `/chats` at the top makes sense.

## [v_0.29.0] - 2026-06-20
### Added
- Slash-command menu: at startup the bot registers the command list with short descriptions via `setMyCommands`, and Telegram shows them as suggestions when typing `/` (a tap inserts the command into the input field). Menu order = order of importance (`/balance`, `/add`, `/transactions`, `/find`, reports, `/categories`, `/settings`, …).
- Admin commands (`/chats`, `/block`, `/unblock`, `/forget`) appear in the menu **only for the admin** — a separate `setMyCommands` call with `BotCommandScopeChat` for the admin's chat; everyone else sees only the user commands (default scope).

### Changed
- Toggle commands (`/hide`, `/silent`, `/hidesavings`, `/charttheme`, `/autoreport`) are intentionally left out of the menu — they're reachable through `/settings`; the commands still work when typed by hand.
- New module `telegram/commands.py` (catalog `USER_COMMANDS` / `ADMIN_COMMANDS`) and `WalletBot._publish_commands()` (called after a successful `get_me`; an error doesn't block startup). No migration.
- 7 new tests in `test_commands.py` (valid names/descriptions, no toggles in the menu, admin menu = user + admin commands in order). 281 → 288.

### Why this release
To make commands discoverable without memorizing syntax: the family types `/` and sees suggestions with descriptions. It's also the groundwork (catalog + default order) for a future release with manual per-chat command ordering.

## [v_0.28.0] - 2026-06-20
### Added
- `/settings` — a single panel for all chat settings with inline buttons. Tapping a button toggles the setting and redraws the panel in place (no message spam). It brings together what used to be five separate commands: silent mode, hidden amounts, hidden savings, chart theme, auto-reports.
- The three boolean toggles (silent mode / hide amounts / hide savings jar) and the chart theme choice (light ↔ dark) flip with a single tap — the button shows the current state.
- Auto-reports in the panel have no hard-coded time buttons (those couldn't express, say, 22:17): on a disabled period the "enable" button asks for a time as a reply (HH:MM) with a «❌ Отмена» button; on an enabled one the set time is shown with a "change" button (a new time, or `off` to disable). Full flexibility with a minimum of buttons.

### Changed
- The old commands (`/silent`, `/hide`, `/hidesavings`, `/charttheme`, `/autoreport`) keep working and their `/help` descriptions stay — `/settings` is a friendly umbrella over them, not a replacement.
- `/start` gains a line about `/settings`; `/settings` added to `/help` (the chat settings block).
- No migration (schema_version stays 14) — every setting already lives in existing `chats` columns and the `report_schedule` table; the existing `chat_repo`/`report_repo` are reused. New: `routers/settings.py`, FSM `Settings.waiting_autoreport_time`, router included in `bot.py` before `text`/`common` (so the reply with a time is caught by the FSM, not the AI intake).
- 7 new tests in `test_settings.py` (panel render for all-off / enabled toggles / dark theme, auto-report with a time → "change" vs "enable", `_schedule_map` from the DB, the time parser, keyboard row count). 274 → 281.

### Why this release
The last roadmap feature: five settings lived in five commands with an `on/off` syntax you had to remember. A panel with buttons shows the whole state at once and toggles with a tap — easier for the family. Auto-reports use a reply with the time (like category renaming) to allow any HH:MM without a scatter of preset buttons.

## [v_0.27.0] - 2026-06-18
### Changed
- The «Дневной план и факт» chart: the legend at the bottom is now coloured — «↑ доход», «↓ в копилку», «↑ из копилки» are each drawn in their marker's colour (blue / purple / teal). The legend used to be grey, while income and savings withdrawals are drawn with the same ↑ arrow and differ only by colour — without a coloured legend there was no way to match a marker's colour to its meaning.
- In monthly mode (many days, events don't fit under the bars) the same coloured legend is added above the «события: …» line, and the events in that line are coloured too — otherwise the income and withdrawal `↑ +N` in the summary were indistinguishable as well.
- Date labels under the chart: on a full month (≈31 bars) the `DD.MM` labels overlapped — now, if the format doesn't fit the bar width, only the day `DD` is shown (the month is in the image header anyway). Day and week, where there's room, keep `DD.MM`. The format is picked by measured width, not by the period name. The label is also properly centred on its bar instead of the old fixed offset.
- `charts.py` only (`render_plan` + helper `_draw_legend`). No migrations, no signature/return changes — 274 tests unchanged.

### Why this release
Prod feedback on the `/chart` chart: colour carried meaning on the chart (income vs savings withdrawal) but the legend didn't explain it, and on the monthly chart the dates merged into a mess. Cosmetic, not a blocker.

## [v_0.26.0] - 2026-06-16
### Added
- `/categories` — category management. A list of all the chat's categories with the number of transactions in each; a tap opens a card with actions. **Rename** (for income and expense categories) happens in place: transactions reference the category by id, so all its records, reports and mapping history pick up the new name, nothing needs moving. **Delete** is allowed only for an empty category (0 transactions) — the button simply isn't shown if the category has anything in it, so history can't be deleted at all.
- Service categories (`saving` «Накопления» and `withdrawal` «Возврат из накоплений») are protected: they can't be renamed or deleted (they carry the budget math; «Возврат» is tied to a name constant).

### Changed
- The startup backfill (`_backfill_seed_categories`) no longer re-seeds missing default categories on every run — it only seeds a chat that has no categories at all (a legacy fix). Otherwise a deleted default (e.g. an unused «ЖКХ») would come back on the next restart. New chats still get the full set on approval; «Возврат из накоплений» self-heals separately through `ensure_withdrawal_category`.
- `/categories` added to `/start` and `/help` (a separate "Categories" block in `/help`).
- Renaming happens within one message: the name prompt has an inline «❌ Отмена» button, and on cancel or success the message mutates in place back into the category card (on success with a `✅ «old» → «new»` header), with no extra «Отменено» and no dangling «пришли имя».
- No migration (existing schema). New: `category_repo.delete` + `category_repo.list_with_counts`; FSM `RenameCategory`; `routers/categories.py`; router included in `bot.py` before `text`/`common`.
- 7 new tests in `test_categories.py` (delete empty / FK block on non-empty, `list_with_counts`, rename keeps transactions, rename to a duplicate → IntegrityError, backfill doesn't resurrect a deleted default / seeds an empty chat). 267 → 274.

### Why this release
From the roadmap: default categories the user didn't need hung around as clutter and went into the AI prompt, and custom ones with awkward names couldn't be fixed. Archiving was rejected — an archived category disappears from the prompt, the AI tries to create one with the same name and hits a `UNIQUE` conflict. So only direct renaming and deleting empty categories, with the service categories protected and a backfill fix, without which deleting defaults wouldn't survive a restart.

## [v_0.25.0] - 2026-06-16
### Added
- `/find` — search and filter transactions in natural language. The bot asks for a reply to its message; the user types or dictates a query («расходы на сигареты за месяц», «всё дешевле 50», «долг другу»), one AI call turns it into a structured filter, and the results are shown in the same UI as `/transactions`. **The AI call happens only on an explicit reply** — by default the bot keeps listening for new transactions as before, with no second call per message (exactly the budget risk that killed Feature C). 0 matches → a hint; 1 → the card right away; >1 → a filtered list. Above the results is a line spelling out what the bot understood. The query can be dictated by voice (Whisper). The prompt message **mutates in place** into the result (no new message, no nudge to reply again); after a one-off AI failure it stays re-replyable.
- The filter: `note_keywords` (OR-ed among themselves — spelling variants/synonyms), `amount_min`/`amount_max` (cheaper/pricier/exact/range), a date range (relative «за месяц»/«сегодня»/«в мае» resolved in the chat's timezone), `category_name`, `kind`. All fields except note_keywords are AND-ed.
- **Grounding the AI in the chat's real data**: the search prompt gets the top-40 actual notes (with their categories) and **only categories with ≥1 transaction**. So the AI returns the exact stored spelling of a note (typos included, as recorded), prefers a real category to a guess from the word, and doesn't suggest an empty category (otherwise a false zero when the records sit in a custom one).

### Changed
- Migration `014_find_feature.sql` (schema_version → 14): tables `search_sessions`, `pending_searches`, column `pending_tx_edits.list_sid`.
- `tx_edit` switched to an opaque list-scope token (the page slot is `"3"` globally or `"3.<sid>"` for a search session): the same `/transactions` view/edit machinery renders either the global list or a filtered selection, and "back" returns to the right one — no new callback handlers, `/transactions` byte-compatible. Filtered pages re-query the DB live (a deletion leaves no "ghosts"). Sessions are stored under a short `sid` with a 24h TTL cleanup; on expiry it degrades gracefully to the global list.
- `pylower()` — a Unicode-aware SQLite function on the connection (the built-in `LOWER` folds ASCII only), for case-insensitive search over Cyrillic notes; existing `LOWER` aggregates untouched.
- New: `transaction_repo.list_by_filters`/`count_by_filters`/`distinct_notes`; `category_repo.list_nonempty_for_chat`; `storage/search_repo.py`; the `SearchFilter` schema + `SearchFilterExtractor` protocol + Groq/Gemini implementations + `FallbackSearchFilterExtractor`; `routers/find.py`; DI wiring and a reply probe in `text.py`.
- Known limitation (deliberate): category and note_keywords are AND-ed so the search "narrows down" (with OR the AI would return almost everything), so a record misfiled under another category (e.g. cigarettes recorded under «Прочее») won't show up when searching by the "right" category.
- 40 new tests in `test_find.py` (filters on each field and combinations + OR, scope-token round-trip, `search_repo` CRUD/TTL, the `SearchFilter` schema, the fallback extractor, handler branches, `distinct_notes`, non-empty categories). 227 → 267.

### Why this release
Feature D from the roadmap: search and filter transactions in words, without memorizing syntax, reusing the `/transactions` UI — the bot only shows candidates and the user deletes/edits them (the bot can't make a mistake and delete the wrong thing). One AI call, gated behind an explicit reply, keeps the load within the free GROQ tier. Grounding in real notes/non-empty categories removes the false "nothing found" results that came up during smoke testing.

## [v_0.24.0] - 2026-06-15
### Added
- `/chart [day|week|month] [N]` — charts for a period plus an AI breakdown, sent as one album. Two charts rendered locally with PIL (Pillow is already bundled for the tray icon — no new dependency, exe size unchanged, financial data never leaves the machine): (1) **category breakdown** — horizontal bar per category, two-coloured into ежедневные/разовые by the `is_lump_sum` flag, so a category dominated by a single big one-off (e.g. a kids-camp booking) is obvious at a glance; (2) **daily plan vs actual** — per-day spend bars coloured against that day's adaptive plan (red = over / grey = ≈ / green = under), with the plan line replayed day-by-day from the bot's own `remaining_per_day` (so it bends on income, savings and overspend, matching what the bot actually showed), and income / savings drawn as text+arrow event markers under the dates (markers, not scaled bars — a 17 700 income would flatten the 600/day spend axis). Optional `N` = periods back: `/chart month 1` = previous cycle, `/chart day 29` = the day 29 days ago. Empty period → plain text, no image.
- AI advice caption — one occasional call (GROQ primary, Gemini fallback) **per report, never on the per-message hot path** (the constraint that sank Feature C). Fed the full per-category, per-note breakdown so it merges synonymous notes (фарш / фарш куриный), catches waste split across many small differently-named entries (incl. inside «Прочее»), and is given the report type + wallet balance + daily plan so day ≠ week and it never complains about "zero income" on short periods. Tuned to not invent savings when spending is reasonable and not judge sensible durable purchases (good shoes that last) just for being pricey.
- `/autoreport day|week|month HH:MM|off` (+ bare `/autoreport off`) — opt-in scheduled reports, **off by default**. Each period independent with its own time. Sends the closed-period summary: day → today at HH:MM; week → Monday, for the previous week; month → on payday (or the 1st), for the previous cycle. A background `ReportScheduler` coroutine lives in the bot's event loop (started beside polling, cancelled on shutdown), ticks every 60 s in each chat's timezone, dedups via the `report_sent_state` table (survives restart, no double-send), and stays silent on an empty period (sends nothing rather than "расходов нет").
- `/charttheme light|dark` — per-chat chart theme, default light.
- Charts and advice respect `/hide`: photos are sent with `has_spoiler` and the advice is wrapped in `<tg-spoiler>` — blurred until tapped, like sensitive media in Telegram channels.

### Changed
- Spending-breakdown label renamed **«Крупные» → «Разовые»** in `/balance` and `/month` — it groups by the one-off (`is_lump_sum`) flag, not by amount, so "разовые" is the accurate word (a 29-грн one-off paper towel isn't "крупная").
- Migration `013_charts_schedule.sql` (schema_version → 13): `chart_theme` column on `chats`, plus `report_schedule` and `report_sent_state` tables. New code: `transaction_repo.aggregate_expense_split` / `aggregate_notes_for_advice` / `wallet_balance_asof`; `chat_repo.set_chart_theme` + `get_by_id`; `storage/report_repo.py`; `telegram/charts.py`, `telegram/report_sender.py`, `telegram/scheduler.py`; `AdviceGenerator` protocol + Groq/Gemini implementations + `FallbackAdviceGenerator`; advice debug-trace in the router.
- 13 new tests in `test_charts_schedule.py` (migration v13 + tables, `report_repo` roundtrip + last-sent, `_should_fire` daily/weekly/monthly + dedup, `period_bounds` offsets, arg parsers, period-aware advice payload) and the «Крупные»→«Разовые» render test updated. 214 → 227.

### Why this release
Feature A from the roadmap: make the budget visible "at a glance" and add a short AI read on where the money went and where it could be trimmed — both on demand (`/chart`) and on an opt-in schedule. The chart design (two-colour split, the burndown becoming a per-day plan-vs-actual with event markers, dark/light themes, photo spoilers) was settled by prototyping against real backup data before any bot code was written. Charts render locally (privacy); the AI runs once per report to stay inside the GROQ free-tier budget.

## [v_0.23.0] - 2026-06-13
### Changed
- `/hide on` no longer spoilers amounts in the **record preview**. When recording (text/voice/receipt) the "распознал → подтверди" message — and the `/add` confirm step — now always shows amounts in the clear, so they can be verified against what the bot parsed without tapping to reveal. After [Подтвердить]/[Сохранить], the resulting message hides the amount under a spoiler as before, and `/balance`, `/savings`, `/month`, `/transactions` and edit cards keep spoilering. Rationale (family feedback): on a crowded bus the current entry is glanced anyway, but scrolling back through confirmed history stays private.
- Implementation: preview renderers now pass a fixed `hide=False` instead of `chat.hide_amounts` — `_build_preview_view` (+ `_compute_warning` gained an explicit `hide` param) in `text.py`, and `_render_add_confirm` in `transactions.py`. Post-confirm/post-save rendering is unchanged (still `chat.hide_amounts`). No new column, command, or dependency.
- 2 new tests in `test_spoiler.py` (AI preview and `/add` confirm show the amount even when `hide_amounts=True`). 212 → 214.

### Why this release
Direct prod feedback: spoilers are great for not flashing a 100k savings balance in public, but forcing a tap on every single entry just to check the bot parsed the receipt/voice correctly was friction. Splitting "live preview" (always visible) from "settled history" (spoilered) keeps both the privacy and the verification.

## [v_0.22.0] - 2026-06-13
### Added
- `--debug` flag (or `WALLET_DEBUG=1/true/yes/on` env) for the dev bot. When on, logging runs at DEBUG and a separate `logs/wallet.debug.log` (rotating 5 MB × 3) captures a full trace: every incoming update (messages, button taps — chat/user/content), every outgoing Telegram API call (method, chat, reply text, button count), AI intake input + extracted result (provider used, confidence, transaction count/kinds), voice transcripts, and `/add` FSM transitions. Purpose: make dev smoke tests verifiable from logs (previously reports/settings commands and button presses left no trace). Off by default — prod is unchanged (INFO, no debug file, no message content logged).
- `telegram/middlewares/debug_trace.py` — `DebugIncomingMiddleware` (Dispatcher outer middleware, registered before `AuthMiddleware` so it sees every update including auth-blocked ones) and `DebugOutgoingMiddleware` (`BaseRequestMiddleware` on `bot.session`, mirroring `SilentSessionMiddleware`). Both are registered **only** when `--debug`, so prod pays zero per-message cost. Message/preview text is clipped to ~300 chars.

### Security
- Secret redaction in logs, **always on (dev and prod)**. `RedactionFilter` (attached to every log handler) scrubs the literal bot token and both AI API keys from any record before it is written, so a leaked secret (e.g. an aiogram error embedding the token in an `api.telegram.org/bot<TOKEN>/` URL) never reaches disk. Installed right after config load via `install_redaction(...)`.
- The main `wallet.log` handler is now explicitly pinned to INFO, so DEBUG content never lands in it even when the logger runs at DEBUG. User message text / transcripts are logged only at DEBUG (dev only); in prod they are treated as private and never written.

### Changed
- 10 new tests in `test_debug_log.py` (redaction scrub/no-op/clean-text, `_debug_enabled` argv+env, incoming/outgoing middleware logging + pass-through, debug-file routing keeping DEBUG out of `wallet.log`). 202 → 212.

### Why this release
The v_0.21.0 smoke exposed that report/settings commands and button presses weren't logged at all, so a user's "it works" couldn't be confirmed under the hood. This adds a dev-only deep trace (gated, zero prod cost) plus airtight secret redaction, so every future smoke test is log-verifiable.

## [v_0.21.0] - 2026-06-13
### Added
- `/hidesavings on|off` — per-chat toggle that removes the savings jar from `/balance` and `/month` so a large accumulated balance next to a small daily allowance doesn't undercut the urge to save. When on, both the "🐷 Накоплено" balance line and the per-cycle "🐷 Копилка" / "• Копилка:" breakdown are dropped from those reports; the wallet figure is unchanged, since savings are still subtracted from it (the perpetual-balance math is untouched — this is purely a display toggle). Mirrors the `/hide` and `/silent` command shape; `/hidesavings` with no arg shows the current state. Migration `012_chats_hide_savings.sql` adds `hide_savings INTEGER NOT NULL DEFAULT 0` (schema_version → 12); `Chat.hide_savings`, `chat_repo.set_hide_savings`, defensive `_row_to_chat` read. Default off.
- `/savings` — on-demand view of the savings jar alone: "🐷 Накоплено всего" plus, when there's activity this cycle, "В этом цикле: Отложено / Возвращено". Works regardless of `/hidesavings` (the point being to hide savings from the budget yet still glance at them when wanted) and respects `/hide` (amounts are spoilered when hiding is on). Renders "🐷 Накоплений пока нет." when the jar is empty.

### Changed
- `_render_budget_block` gains a `show_savings` flag (default true) gating the balance line and the cycle savings sub-paragraph; `cmd_balance`/`cmd_month` pass `show_savings=not chat.hide_savings`. `_render_period_overview` reads `chat.hide_savings` directly (as it already does for `hide_amounts`) to drop the "🐷 Копилка:" section. New `_render_savings_block` helper backs `/savings`.
- `common.py` `HELP_TEXT` gains a `/savings` line in the reports section and a `/hidesavings on|off` line in the chat-settings section.
- 7 new tests in `test_hide_savings.py` (migration v12, `set_hide_savings` persistence + default, budget block hides both savings views when off, period overview hides Копилка, savings block renders balance + cycle / hides zero cycle lines / empty case). 195 → 202.

### Why this release
Driven by daily family use: a 100k savings jar shown next to "5000 left for 10 days" reads as reassurance rather than a reason to economize. Hiding savings from the budget — while keeping the math intact and a dedicated `/savings` command — separates the spending wallet from the jar. Latest of the display-modes group (after spoilers and silent).

## [v_0.20.0] - 2026-06-12
### Fixed
- Balance/report breakdown silently omitted withdrawals. `_render_budget_block`'s "В этом цикле" section listed income, savings-out and spending but never `withdrawal_total`, so once a chat had any "возврат из накоплений" the listed lines no longer reconciled with the wallet figure (e.g. saved 5000, returned 2500 → "🐷 Накоплено: 2500" but the breakdown only showed "−5000"). The savings rows are now a grouped "• Копилка:" sub-paragraph showing both "Отложено" and "Возвращено", so the arithmetic visibly adds up (income +returned −saved −spent = wallet).

### Changed
- `telegram/format.py` — new `fmt_money(value, currency)` (number and currency joined by a non-breaking space so the currency can't wrap to its own line on narrow phones like an iPhone 8) and `money(value, currency, hide)` (= `fmt_money` + optional spoiler). Reports now format every currency-bearing amount through `money()`.
- `_render_budget_block` reworked: "Кошелёк для трат" → "Кошелёк" (there's only one wallet vs the savings jar); the cycle breakdown is grouped into "• Копилка:" (Отложено/Возвращено) and "• Траты:" (Крупные/Ежедневные) sub-paragraphs with short labels. Two new flags: `show_daily_plan` and `show_breakdown`.
- De-duplicated `/month`. It rendered the per-category overview **and** the budget block's "В этом цикле" summary — the same totals twice. `/month` now passes `show_breakdown=False` (overview already itemizes by category), keeping only Кошелёк / Накоплено / На день below it. `/month`'s overview also merges the saving and withdrawal kind-sections into one "🐷 Копилка:" group (Отложено / Возврат).
- De-duplicated the daily plan in `/balance`. The plan appeared as both the budget block's "На день: X × N дн." and the today block's "/ план X". `/balance` now passes `show_daily_plan=False` (the today block carries the plan), and the today block's plan line gained the "× N дн." suffix via a new `TodayPosition.days_left`. `/month` keeps its own "На день" line (it has no today block).
- NBSP applied to the daily-overspend warning and all report totals, so amounts like "789.47 UAH" stay intact when wrapping.
- 11 new tests in `test_budget_render.py` (fmt_money NBSP, wallet rename, grouped savings/spending, withdrawal line present, no-withdrawal hides the line, show_daily_plan/show_breakdown flags, today plan carries days, /month overview groups savings). test_spoiler NBSP assertions updated. 184 → 195.

### Why this release
Balance-display polish driven by using the bot daily with family. The withdrawal omission was a real reconciliation bug; the rest tightens `/month` (which felt redundant and cluttered next to the cleaner `/balance`) and fixes amount wrapping on small phones.

## [v_0.19.0] - 2026-06-12
### Added
- `/silent on|off` — per-chat quiet mode. When on, the bot's outgoing messages in that chat arrive without a notification sound (`disable_notification=True`), useful in a shared group chat. Mirrors the `/hide` command shape; `/silent` with no arg shows the current state. Migration `011_chats_silent.sql` adds `silent INTEGER NOT NULL DEFAULT 0` (schema_version → 11); `Chat.silent`, `chat_repo.set_silent`, defensive `_row_to_chat` read. Default off.
- `telegram/middlewares/silent.py` — `SilentSessionMiddleware`, a `BaseRequestMiddleware` registered on `bot.session`. It sets `disable_notification` once per outgoing API call instead of threading the flag through ~20 send sites: for any send method that has a `disable_notification` field left unset (`None`) and an integer `chat_id`, it looks the chat up and sets the flag to that chat's `silent` value. Methods without the field (`EditMessageText`, `AnswerCallbackQuery`, `GetMe`, …) pass through untouched, so message edits and callback popups are unaffected (Telegram doesn't ring for those anyway).

### Changed
- Proactive messages always ring, ignoring any `silent` (including the admin's own): the admin "new chat requesting access" DM (`auth_service.dm_admin_request`) and the "access granted" message to a freshly-approved chat (`auth.py`) now pass `disable_notification=False` explicitly, so the middleware leaves them alone. Rationale (user's framing): silent should suppress only replies to the user's own actions, not messages the bot initiates.
- `common.py` `HELP_TEXT` gains a `/silent` line; the "access-request notifications always ring" detail lives in the admin-only HELP section (`admin.py` `_ADMIN_EXTRA`), not in the line every user sees.
- 7 new tests in `test_silent.py` (migration v11, `set_silent` persistence + default, middleware mutes a silent chat / keeps sound for non-silent / unknown chat / does not override an explicit `False` / ignores methods without the field). 177 → 184.

### Why this release
Second of the "display modes" group (after spoilers; next: hide-savings). Requested so the bot is "less naggy" in a group chat shared with family — when one member records something, the other was getting double notifications (from the person and from the bot). The session-middleware approach keeps the change to one place rather than every send call.

## [v_0.18.0] - 2026-06-12
### Added
- `/hide on|off` — per-chat spoiler mode. When on, every displayed money amount is wrapped in a Telegram `<tg-spoiler>…</tg-spoiler>` tag (hidden until tapped), like Monobank/Privat24 hidden balances. Mirrors the `/maxplan` command shape; `/hide` with no arg shows the current state. Migration `010_chats_hide_amounts.sql` adds `hide_amounts INTEGER NOT NULL DEFAULT 0` (schema_version → 10, auto-discovered); `Chat.hide_amounts`, `chat_repo.set_hide_amounts`, defensive `_row_to_chat` read. Default off — existing chats are unaffected until they opt in.
- `telegram/format.py` — two helpers reused across routers: `hide_money(token, hide)` wraps an already-formatted money token in a spoiler when `hide` is set, and `esc(s)` = `html.escape` for dynamic text.

### Changed
- Money-rendering messages now always go out with `parse_mode="HTML"` (previously plain text), and all user-controlled text inside them — category names, transaction notes, voice transcripts — is HTML-escaped via `esc()` so stray `<`, `>`, `&` cannot break rendering. The spoiler wrap is applied only when the chat has `hide_amounts` set; with it off, HTML output is visually identical to the old plain text. Touched render helpers and their sends in `reports.py` (`/day /week /month /balance`, `/maxplan`), `text.py` (AI/voice/receipt preview, daily-spend warning, category picker, non-negativity block, confirm summary), `transactions.py` (`/add` confirm + success), and `tx_edit.py` (transaction cards via the `_safe_edit` funnel, card refresh, edit confirmations). The approach is per-message rather than a global default `parse_mode`, to keep the blast radius to messages that actually show money.
- `/transactions` list — amounts live on inline-button labels, which Telegram does not parse as HTML, so they cannot be spoilered. When `hide_amounts` is on, the amount on each list button is masked as `•••` instead; the real figure is revealed by opening the (spoilered) card. Alert popups (`callback.answer(show_alert=True)`) are also plain text, so non-negativity blocks omit the numeric figure when hiding is on rather than leaking it.
- `common.py` `HELP_TEXT` gains a `/hide` line in the chat-settings section.
- 9 new tests in `test_spoiler.py` (migration reaches v10, `set_hide_amounts` persistence + default, `hide_money`/`esc`, budget-block spoiler wrap, `_render_row` masking, preview escaping). 168 → 177.

### Why this release
First of the "display modes" group (next: `/silent`, then a hide-savings toggle). Requested for privacy in public — the user's framing was "like Monobank/Privat24, so people next to me on the bus can't see how much I earn". Spoilers require HTML, and the app had no global `parse_mode`, so the bulk of the work was converting money messages to HTML safely (escaping every dynamic field) rather than the toggle itself.

### Known limitations
- Inline-button amounts can't be spoilered (Telegram limitation); the `/transactions` list masks them as `•••` instead, which is privacy-equivalent but not a reveal-on-tap spoiler.
- The amount-edit "…но не более X" hint and block alerts drop the figure entirely when hiding is on (plain-text contexts can't render a spoiler).

## [v_0.17.0] - 2026-06-11
### Added
- `domain/budget.py` — non-negativity validation layer (pure arithmetic over the perpetual balances `build_cycle_budget` already computes, no DB changes). `kind_delta(kind, amount)` returns how an operation moves `(wallet, savings)`: income `(+a, 0)`, expense `(−a, 0)`, saving `(−a, +a)`, withdrawal `(+a, −a)`. `check_conservation(conn, chat_id, tz, pay_day, items, *, replace=None)` projects the balances after a batch of `(kind, amount)` items and returns a `ConservationCheck` (`ok`, `wallet_after`, `savings_after`, `violated` ∈ {`"wallet"`, `"savings"`, `None`}, `wallet_base`, `savings_base`); `replace=(old_kind, old_amount)` removes an edited transaction's prior contribution first. `max_editable_amount(base_wallet, base_savings, kind)` gives the upper bound for an edit (expense/saving → wallet, withdrawal → savings, income → `None`). `_NEG_EPS = 0.005` guards against float noise.
- `telegram/routers/text.py` — AI/voice/photo/PDF previews now validate the **combined** effect of all parsed items. When the batch would drive a balance below zero, `_build_preview_view` builds the keyboard with `allow_confirm=False` (`_build_confirm_keyboard` drops the "✅ Подтвердить" row, keeps Cancel / 📂 / 🔁) and `_render_preview_text` appends a `🚫` block line. A defensive re-check in `on_confirm_ok` re-runs `check_conservation` before the commit loop (guards the race where another pending in the same chat changed the balance between preview and tap).
- `telegram/routers/transactions.py` — `/add` confirm step (`_render_add_confirm`) hides "✅ Сохранить" + shows the block line when the single transaction would go negative; `on_confirm` re-checks before writing.
- `telegram/routers/tx_edit.py` — `/transactions` amount edit (`_apply_amount`) validates the new value **before** writing and rejects it like an invalid number (keeps the prompt open, nothing written); the "сменить сумму" prompt now shows the ceiling ("…но не более X") via `_balance_base` + `max_editable_amount`. Kind change (`_act_kind`) is validated too (e.g. income→expense doubles the wallet hit) and blocked via alert. Date/category/note edits are untouched — they don't change perpetual totals.
- `tests/test_conservation.py` — 21 tests: per-kind deltas, expense/saving/withdrawal/income boundaries, combined multi-item, edit `replace` (including kind change and the 5300+25=5325 ceiling example), EPS boundary, `max_editable_amount`, and the legacy-negative-savings scenario. 147 → 168 tests.

### Changed
- `check_conservation` blames a balance only when the operation **lowers it relative to the current state** and it ends below zero (`after < −EPS and after < current − EPS`), not whenever it is simply negative. A chat with a pre-existing negative balance (e.g. savings left at −4400 by test withdrawals logged before validation existed) no longer has every operation blocked by that stale figure — an expense, which doesn't touch savings, is judged only against the wallet. Digging a balance deeper (a withdrawal that worsens already-negative savings) is still blocked; an operation that recovers it (a saving) is allowed. For edits the comparison is against the real current balance (which includes the edited row), not the post-`replace` intermediate, so lowering a saving below what prior withdrawals already consumed is correctly blocked.

### Why this release
Second of the "money conservation" group. v_0.16.0 added withdrawals but nothing stopped a withdrawal larger than the savings jar, an expense larger than the wallet, or out-of-order entry from minting negative balances — and because the perpetual wallet subtracts savings forever, a stuck negative could otherwise only be fixed by deleting history. The block mechanism is deliberately "don't offer commit" (hide the confirm button / reject the edit pre-write) rather than write-then-rollback, which would fight the parallel-intake and cancel machinery. The combined-batch rule matches the architecture (one confirm button commits all receipt items at once). Income never blocks.

### Known limitations
- Out-of-order entry still produces friction by design: logging an expense before the income that covers it is blocked until the income is entered (the user's own discipline model — "взяла в долг у сына 2к" counts as income). This is intended, not a bug.
- The "…но не более X" edit hint shows an upper bound only; for the rare case of *lowering* a saving/withdrawal below what the other side already consumed, the hard check still blocks correctly but the hint text (an upper bound) is not the most descriptive message.

## [v_0.16.0] - 2026-06-11
### Added
- New transaction kind `"withdrawal"` ("возврат из накоплений") — the mirror of `saving`. A withdrawal moves money from the savings jar back to the spendable wallet without changing total wealth: `wallet += amount`, `savings −= amount`. Added to `TransactionKind` Literal in both `domain/models.py` and `ai/schemas.py` (the Pydantic `ParsedTransaction.kind` and Gemini `response_schema` pick it up automatically; Groq self-corrects via its existing retry-on-validation-error path). No DB migration: `kind` is a free `TEXT` column with no CHECK constraint.
- `domain/budget.py` — `build_cycle_budget` formula updated: `wallet_balance = Σincome − Σsaving − Σexpense + Σwithdrawal`, `savings_balance = Σsaving − Σwithdrawal`. New cycle-scoped field `MonthBudget.withdrawal_total` for reports.
- `storage/seed.py` — new default category `("Возврат из накоплений", "withdrawal")` + `WITHDRAWAL_CATEGORY_NAME` constant + `ensure_withdrawal_category(conn, chat_id)` (get-or-create). Existing chats get the category via the startup `_backfill_seed_categories` (idempotent `seed_categories_for_chat`), so no manual step.
- `telegram/routers/transactions.py` — `/add` shows a "💵 Возврат" kind button (auto from `_KIND_LABELS`); picking it skips the category step entirely (withdrawal has exactly one logical category — ensured via `ensure_withdrawal_category`) and goes straight to amount.
- `ai/prompts.py` — compact prompt teaching (≈70 tokens): `withdrawal` added to the JSON schema line and the kind rule (`вернуть/снять/забрать из накоплений`), one worked example, and the is_lump rule now says income/saving/withdrawal are always `false`. AI maps these to `category_name="Возврат из накоплений"`. No second AI call — token budget unaffected.
- 3 new tests: `test_budget_withdrawal_moves_savings_back_to_wallet`, `test_build_cycle_budget_withdrawal_moves_money`, `test_withdrawal_raises_target`. 144 → 147.

### Changed
- `withdrawal` added to every kind label/emoji map and kind-selection keyboard: `text.py`/`transactions.py`/`reports.py` `_KIND_LABELS`, `tx_edit.py` `_KIND_EMOJI`/`_KIND_LABEL`/`_KIND_FULL` + the `_kind_menu_kb` tuple, and the `_render_period_overview` grouping tuple (so `/month` shows a "💵 Возвраты" section). `_render_budget_block` "🐷 Накоплено" line is automatically correct because `savings_balance` now nets withdrawals.
- `telegram/routers/text.py` `_build_confirm_keyboard` — the per-item "📂 категория" button is no longer shown for `withdrawal` items in the AI preview (a withdrawal has a single fixed category, so the picker was pointless).

### Why this release
First of the "money conservation" group. After v_0.15.0 made savings subtract from the spendable wallet permanently, there was no way to move money back out of the savings jar except deleting history. `withdrawal` is the release valve: e.g. saving toward a goal, then "верни 70000 из накоплений" → "расход 70000 путёвка", with full audit trail and nothing deleted. Shipped on its own (split from the non-negativity validation that follows) for clean rollback and smoke testing.

### Known limitations
- No non-negativity validation yet: a withdrawal larger than the accumulated savings drives `savings_balance` negative (and `/add` does not block it). This is the very next release (block the confirm button when a transaction would push wallet or savings below zero). Until then withdrawals assume the user withdraws no more than is saved.

## [v_0.15.0] - 2026-06-11
### Added
- `storage/transaction_repo.py` — `sum_by_kind_all(conn, chat_id)`: sums transaction amounts grouped by kind over the chat's **entire history**, no date predicate. Mirror of `sum_by_kind` minus the `occurred_at` filter.
- `domain/budget.py` — `MonthBudget` gains two perpetual fields: `wallet_balance` (= Σincome − Σsaving − Σexpense across all time) and `savings_balance` (= Σsaving across all time), plus `max_daily_plan` (clamp ceiling, `None` = no cap). `build_cycle_budget` now also reads `sum_by_kind_all` to populate them and takes a keyword-only `max_daily_plan`.
- `migrations/009_chats_max_daily_plan.sql` — `ALTER TABLE chats ADD COLUMN max_daily_plan REAL` (nullable, `NULL` = no cap). schema_version → 9. Auto-discovered by the migration runner and PyInstaller spec glob; no registration needed.
- `domain/models.py` `Chat` gains `max_daily_plan: float | None = None`. `chat_repo.set_max_daily_plan` mirrors `set_pay_day`; `_row_to_chat` reads the column defensively (`"max_daily_plan" in row.keys()`).
- `telegram/routers/reports.py` — `/maxplan N` command (model: `cmd_setpayday`): sets the daily-plan ceiling; `/maxplan off` clears; `/maxplan` with no arg shows the current value. Accepts comma decimals, rejects ≤ 0. `common.py` `HELP_TEXT` gains a `/maxplan` line in the chat-settings section.
- New tests: `test_spend_check.py` adds `test_prior_cycle_balance_carries_into_target` (income dated in a *previous* cycle still feeds the daily target — proves perpetual ≠ cycle-scoped), `test_max_daily_plan_caps_target`, `test_max_daily_plan_above_target_has_no_effect`. `test_reports.py` adds `test_budget_remaining_per_day_uses_wallet_balance`, `test_budget_max_daily_plan_caps_per_day`, `test_budget_max_daily_plan_above_has_no_effect`, `test_set_max_daily_plan_persists`, and `wallet_balance`/`savings_balance` assertions on the two `build_cycle_budget` tests. 137 → 144 tests.

### Changed
- `domain/budget.py` — `remaining_per_day` now divides **`wallet_balance`** (perpetual) by `days_remaining`, then clamps to `max_daily_plan` if set. Previously it divided the cycle-scoped `remaining` (= cycle income − cycle saving − cycle expense). This is the core fix: an unspent balance now survives the cycle boundary automatically because it is computed from the full ledger, not from the current cycle's slice. Changing `/setpayday` (or moving a transaction's date across the boundary) no longer makes money vanish — cycle bounds only affect the `days_remaining` denominator and the per-cycle breakdown, never the wallet balance. `remaining`, `available`, `available_for_daily`, `target_day` are kept unchanged for the per-cycle breakdown. `today_position` / `check_today_spend` take and forward `max_daily_plan`; `reports.py`, `text.py`, `transactions.py` pass `chat.max_daily_plan` through.
- `telegram/routers/reports.py` — `_render_budget_block` restructured. Headline is now `💰 Кошелёк для трат: <wallet_balance>` (the perpetual spendable balance) plus `🐷 Накоплено: <savings_balance>` when savings exist, followed by an "В этом цикле" breakdown (Доход / [В накопления] / [Крупные траты] / Потрачено ежедневных) and `На день: <plan> × <days> дн.`. When the `max_daily_plan` clamp is active the line gains a `(ограничено лимитом N)` note. Replaces the previous single cycle-scoped "Доступно сейчас" figure, which competed with the new perpetual headline.

### Why this release
On prod v_0.13.0 the family hit exactly the edge the v_0.14.2 payday fix warned about: after `/setpayday` was set back to 10, the new cycle started empty and `/balance` showed 0 even though the previous cycle had ~453 left over. The roadmap "carry-over" idea was originally a per-cycle transfer event, but that design is fragile — its idempotency key is the cycle start date, so changing `pay_day` re-triggers it and mints duplicate phantom income (flip 10→11→12→10 → 4× the leftover). The chosen model instead makes the wallet balance a perpetual sum of the whole ledger: the leftover never "transfers" because it never left. No `/carryover` command, no materialized transactions, no duplication possible by construction. `maxplan` ships alongside because once leftover carries forward, an uncapped end-of-cycle daily plan ("голодные глаза") invites needless spending — `/maxplan` lets a chat cap the daily figure so the surplus accumulates toward savings or a planned large purchase instead.

### Known limitations
- Savings are subtracted from the spendable wallet for the entire history and there is **no withdrawal mechanism yet** — moving money back from the savings jar to the spendable wallet (for a planned goal like a trip) requires the upcoming "money conservation" release (a 4th `withdrawal` transaction kind). Until then accumulated savings can only be freed by deleting the saving rows via `/transactions`. Currently moot: no chat has any savings logged.
- No non-negativity validation yet — a chat that logs expenses without income (or saves/spends more than it holds) shows a negative wallet balance; the daily plan floors at 0. Validation (blocking the confirm button when a transaction would push the wallet or savings below zero) ships with the same upcoming "money conservation" release.

## [v_0.14.2] - 2026-06-10
### Fixed
- `telegram/routers/text.py` — PDF receipts (`message.document` with `mime_type=application/pdf`) were silently dropped. The existing `on_free_photo` handler filtered on `F.photo` and only matched compressed JPEG previews; PDFs fell through every router with no log, no reply. New handler `on_free_pdf` mirrors the photo flow: downloads the document, validates against a new `MAX_RECEIPT_PDF_BYTES = 10_000_000` cap (banks/АТБ PDFs commonly run 2–8 MB), and passes the bytes to `ReceiptParser.parse(pdf, "application/pdf", ctx)`. The `ReceiptParser` protocol already parameterized `mime`, and `GeminiReceiptParser` already used `Part.from_bytes(data=..., mime_type=mime)` — Gemini accepts PDFs natively, so no SDK changes were needed. PDF with a text layer (АТБ, Сільпо, Епіцентр) is also cheaper and more reliable than a phone screenshot for Gemini, since the model reads the embedded text instead of running multimodal OCR on raster pixels.
- `infra/clock.py` — payday cycle was off by one day. `_midnight_after_pay_day` literally did `base + timedelta(days=1)`, so `/setpayday 10` produced a cycle starting on the 11th instead of the 10th. Semantically the old code treated payday as "the last day of the old cycle"; users expect the opposite — "payday = the day my salary arrives = first day of the new cycle". Renamed to `_midnight_of_pay_day` (returns midnight of the payday itself), and changed the branch condition in `cycle_bounds_utc` from `now_local.day > pay_day` to `>= effective_payday` (clamped against month length, so payday=31 in February correctly compares against 28). Existing tests `test_cycle_bounds_*` updated to the new semantics; `test_cycle_bounds_on_pay_day_is_last_day_of_cycle` renamed to `test_cycle_bounds_on_pay_day_starts_new_cycle`; new test `test_cycle_bounds_payday_31_on_feb_28_starts_new_cycle` covers the clamped-payday-equals-today edge case.
- `domain/budget.py` and `telegram/routers/reports.py` — `current_target()` returned a *growing* value as the cycle progressed because the numerator was the full `available_for_daily` while the denominator (`days_remaining`) kept shrinking. By the last day of a cycle the bot reported `Target/день: 3000 × 1 дн.` even when only 453 was actually left to spend. Deleted `current_target`; `today_position` and `check_today_spend` now use the already-existing `remaining_per_day` (= `remaining / days_left`, which uses `available - expense_total` in the numerator — what users actually want). `_render_budget_block` rewritten into an arithmetic top-to-bottom layout: `Доход цикла → Накопления −X → [Крупные траты −X] → Потрачено ежедневных −X → blank line → Доступно сейчас → На день`. Replaces the previous "Доступно: 3000" header line which actually meant `income − savings` and confused users into thinking it was the current remaining balance. Tests `test_today_position_under_plan` and `test_today_position_over_plan` updated for the new formula; new regression test `test_today_position_target_shrinks_with_spending` locks in the bug-was-here behaviour; two stale `test_budget_current_target_*` tests removed.

### Why this release
Real family use on v_0.13.0 surfaced three bugs in one session (07–09.06.2026): mother sent an АТБ PDF receipt → bot silent; set `/setpayday 10` → cycle showed `11.05 — 11.06`; `/balance` displayed `Target/день: 3000 × 1` while the actual remaining was 453 — "math doesn't add up". All three are now fixed in one patch. No schema migration, no new dependencies. Existing users — including the prod chat with `pay_day=9` — will see their cycle boundary shift by one day after the update: a salary deposit made before the new boundary will land in the *previous* cycle and the current cycle will start empty. The fix-up is either `/setpayday <day of last salary deposit>` or just re-entering the income transaction in the new cycle when the next salary arrives.

### Known limitations (carried over)
- Receipt scanning still does not subtract per-item discounts (ЗНИЖКА lines on АТБ receipts) — item sums may differ from the receipt total by ±0.5 UAH per item. Same workaround as v_0.13.0: edit affected rows via `/transactions`.
- PDF without a text layer (rare for fiscal receipts but possible) gets treated by Gemini as a raster image — same accuracy as a JPEG screenshot.

## [v_0.14.1] - 2026-06-09
### Changed
- `telegram/routers/text.py` — three rate-limit reply strings now use the same neutral wording, "Сервис распознавания занят. Попробуй через минуту[ или напиши текстом]." Previously the receipt path leaked "Gemini", the voice path leaked "Whisper", and the text-extract path used a different phrasing ("AI-провайдер занят"). Provider names no longer surface to end users — if/when the underlying model switches (e.g. Whisper → another STT, Gemini → Claude), the copy stays correct without a code change. Voice keeps the "или напиши текстом" fallback hint.

## [v_0.14.0] - 2026-06-08
### Added
- `migrations/008_pending_tx_edits.sql` — new `pending_tx_edits` table (`chat_id` FK CASCADE, `prompt_msg_id`, `transaction_id` FK CASCADE, `field` CHECK in `amount|note|date|new_category`, `card_msg_id`, `list_page`, `created_at`) with composite primary key `(chat_id, prompt_msg_id)`. Persists the "waiting for user reply" state across bot restarts.
- `storage/transaction_repo.py` — write methods: `list_recent(limit, offset)`, `count_for_chat()`, `update_amount/note/occurred_at/category/kind/is_lump_sum`, `delete`. All updates take `chat_id` as a safety filter so a forged callback cannot mutate another chat's row.
- `storage/pending_tx_edits_repo.py` — `create / get_by_prompt_msg / delete / cleanup_stale(hours)`. `INSERT OR REPLACE` on conflict so re-prompting on the same message id just overwrites the old expectation.
- `telegram/routers/tx_edit.py` — new router with `/transactions` command, list view (10 per page, `← Старее` / `Новее →` / `Закрыть` navigation), per-transaction card view (date, kind, category, amount, note, source, lump flag), and inline editing of every field. Date editing offers `Сегодня` (snap to today, absolute) + `-1/+1/-3/+3/-7/+7 дн` (deltas relative to the transaction's current date) + `✏ Свой ввод (reply)` for `DD.MM.YYYY` / `DD.MM`. Category editing reuses a 2-column picker + "✏ Создать новую" via reply. Amount and note editing use reply-based input. Type switch resets lump flag when toggling to/from expense.
- Reply handler `maybe_handle_tx_edit_reply` called from `on_free_text` and `on_free_voice` before existing intake — picks up replies to `pending_tx_edits` prompts and applies them. Survives bot restart because state lives in DB. **All edit UI lives in one message:** card → sub-menu → reply prompt → updated card are all `edit_text` calls on the same Telegram message, never new messages — so the chat doesn't fill up with stale dialog clones. Reply consumes the prompt and refreshes the card in place; if the message is older than 48h and edit fails, the refreshed card is sent as a fresh reply instead.
- Startup GC: `__main__` also purges `pending_tx_edits` older than 24h after migrations run (same pattern as `pending_extractions` since v_0.10.0). Stale rows are also cleaned proactively when the user navigates "← Назад" out of a reply prompt without answering.
- 24 new tests across `test_tx_edit_repo.py` (15: list ordering, pagination, chat isolation, all updates with cross-chat protection, idempotent delete) and `test_pending_tx_edits_repo.py` (9: CRUD, INSERT-OR-REPLACE on conflict, chat isolation, cascade on chat delete and on transaction delete, stale cleanup).

### Changed
- `WalletBot.__init__` wires `tx_edit_router` between `transactions_router` and `reports_router`. Order matters because `common_router` is the catch-all and must stay last.
- `common.py` `HELP_TEXT` gains a "Просмотр и правки" section; `START_TEXT` lists `/transactions` in the main commands block.

### Why this release
Until v_0.13.0 there was no way to fix a transaction after the preview was confirmed. The intake-time 📂 picker could only change the category — wrong amount, wrong note, wrong date all required raw SQL to fix. v_0.14.0 makes every field of every transaction editable from inside the bot, with the same UX patterns already used for intake (reply-based for free-text fields, inline buttons for enumerated choices). This is also the foundation for a future v_0.17.0 "find by description" AI feature — once an edit UI exists, an AI search layer can route findings into it.

### Known limitations
- The AI extractor does not currently understand future dates ("завтра потрачу на квартплату 3500" likely records today's date, not tomorrow's). Workaround: open `/transactions`, tap the row, tap 📅 Дата → "Завтра". A future change to `SYSTEM_PROMPT` could teach the AI to handle future dates directly.
- No audit log of edits. If a wrong edit is made there is no "undo" — the user has to remember the previous value. Acceptable for a single-user pet project; revisit if multiple users start sharing chats actively.
- Telegram refuses `edit_message_text` on messages older than 48h. On fail, the router falls back to sending the updated state as a new message — the original card stays stale but the user gets the latest state.

## [v_0.13.0] - 2026-06-08
### Added
- `ai/interfaces.py`: new `ReceiptParser` Protocol — `async def parse(image: bytes, mime: str, ctx: ChatContext) -> ExtractedIntent`. Returns the same `ExtractedIntent` shape as text/voice extractors, so the whole intake pipeline (preview, picker, lump toggle, confirm) is reused as-is.
- `ai/receipt_provider.py`: `GeminiReceiptParser` via `google-genai` multimodal — sends an inline JPEG part + a text prompt to `gemini-2.5-flash` with `response_schema=ExtractedIntent`. Same error-class hierarchy as text-Gemini.
- `ai/prompts.py`: `RECEIPT_SYSTEM_PROMPT` with explicit rules for fiscal receipts — extract each item line as a separate transaction, ignore "ИТОГО / СУМА / НДС / СДАЧА" non-item rows, prefer Аптека/Бытовая химия/etc. over Прочее, OCR-confidence calibration, "if photo is not a receipt → empty result with clarification". `build_receipt_user_prompt(ctx)` reuses the shared `_build_context_block(ctx)` helper (extracted from `build_user_prompt` to avoid duplication) — so receipts also get the categories list and the `learned_mappings` history block from v_0.12.0.
- `telegram/routers/text.py`: `on_free_photo` handler with `MAX_RECEIPT_BYTES = 5_000_000`. Downloads the largest resolution from `message.photo[-1]`, calls `ReceiptParser`, feeds the result through the new shared `_process_extracted_intent` helper with `source="receipt"` and `intro="📸 Распознал чек:"`.
- Pipeline refactor: extracted `_build_chat_context(conn, chat)` and `_process_extracted_intent(message, result, ...)` from the previously monolithic `_run_intake_pipeline`. Photo handler and text/voice handler now share the post-extraction logic — adding a new intake source (e.g. PDF, video) is now ~30 lines instead of ~70.
- `WalletBot.__init__` accepts a `receipt_parser` parameter; `__main__.py` builds `GeminiReceiptParser` from the same Google AI Studio key as the text fallback; aiogram DI propagates it to the new handler via `dp.start_polling(..., receipt_parser=parser)`.
- 5 new tests in `test_receipt_provider.py`: happy path (multi-item parse), unreadable receipt (clarification), empty Gemini response (`AIBadResponse`), invalid JSON (`AIBadResponse`), rate limit (`AIRateLimited`). Existing `_build_chat_context` / `_process_extracted_intent` indirectly tested by existing `test_learned_mappings.py` and the smoke test.

### Known limitations
- Receipt total may differ from item sum by a small "знижка / скидка / ИТОГО round-down" amount (typically ±0.05–0.50 UAH). AI extracts items correctly but does not apply the discount line — discount handling is intentionally deferred. If/when it becomes a real annoyance, the plan is to have the parser also return `receipt_total` and add a "sum mismatch" warning to the preview, letting the user decide whether to fix manually or accept the rounding.
- OCR is non-deterministic on Cyrillic — same receipt may transliterate as "перец" once and "перець" another time. `learned_mappings` from v_0.12.0 treats these as distinct keys; a future fuzzy-match pass could collapse them.
- Free-tier Gemini multimodal occasionally returns 429 under concurrent intake load (photo + voice + text at once). The handler surfaces "Gemini занят, попробуй через минуту" and the retry works — same pattern as text/voice rate-limit handling, not logged as a warning (rate-limit is expected behavior on free tiers).

## [v_0.12.0] - 2026-06-08
### Added
- `migrations/007_transactions_note.sql` — adds nullable `note TEXT` column to `transactions`. The AI-extracted short item name (e.g. "молоко", "стики") was being shown in the preview and the persisted confirm message but was lost on confirm; it is now stored per row so the bot can learn from history.
- `transaction_repo.top_note_category_mappings(conn, chat_id, limit=30)` — returns the top-N most-frequently-used `(note → category)` pairs for a chat. Case-insensitive grouping on note. Ties broken by frequency; the dominant category per note wins (e.g. if "стики" went to Сигареты 3× and to Прочее 1×, the mapping is `стики → Сигареты`).
- `ChatContext.learned_mappings: list[tuple[str, str]]` — passed to the AI on every extraction call.
- `SYSTEM_PROMPT` rule about "История соответствий чата": when the user-message contains the mappings block, the AI must prefer the listed category for matching or near-matching items (synonyms, declensions, case) over its own guesses.
- `build_user_prompt` renders the mappings block right after the categories block (only when non-empty), as `- "note" → category` lines.
- 11 new tests in `test_learned_mappings.py` covering the repo query, case-insensitive grouping, dominant-category resolution, null/empty note skipping, limit, per-chat isolation, note round-trip, and prompt rendering with/without mappings.

### Changed
- `transaction_repo.create(..., note=None)` — accepts a new optional `note` parameter. AI-confirm path in `text.py` passes `t.note` from the parsed transaction; manual `/add` flow does not set note (it is item-less by design).
- `Transaction` dataclass gains a `note: str | None = None` field.
- `_row_to_transaction` reads the `note` column when present (backward-compatible with old rows where it stays `None`).

### Notes
- Memory only helps for items previously confirmed in the chat. A first-ever item (e.g. "хитсы" before its first correction) still gets the AI's initial guess; after one user correction via 📂 picker, subsequent occurrences are auto-classified. This is by design — the feature learns from corrections, it does not predict unseen items.
- Migration 007 is additive (`ALTER TABLE ADD COLUMN`) and safe on the prod DB. Old transactions get `note = NULL` — no backfill from `raw_input` (the AI's note is not recoverable from the original message text reliably).
- Full benefit visible after ~a week of normal family use as common items accumulate confirmed mappings.

## [v_0.11.0] - 2026-06-08
### Added
- `migrations/006_pending_awaiting_new_cat.sql` — adds nullable `awaiting_new_cat_for_idx INTEGER` column to `pending_extractions` to track which preview item is currently waiting for a user-typed new category name.
- Per-item `📂 «{item}» → {category}` button on every preview (text, voice). Click → preview message is edited to show a category picker for that item (existing categories of the same kind in two columns, current category marked with `✓`).
- Category picker buttons: pick any existing category (`txc:catpick:<pid>:<idx>:<cat_id>`) or start a "create new" flow (`txc:catnew:<pid>:<idx>`). Returns to preview view via `← Назад` (`txc:catback:<pid>`).
- Create-new flow: clicking `✏ Создать новую` sets `awaiting_new_cat_for_idx` on the pending row and edits the preview message to "Ответь на это сообщение названием новой категории". User replies (text OR voice) — the reply is detected by `reply_to_message.message_id == preview_msg_id`, the name is validated (≤30 chars, no leading `/`) and applied. Voice replies are transcribed via Whisper first.
- Case-insensitive existing-category match on the reply path: if user replies with a name that already exists (e.g. `сигареты` when chat already has `Сигареты`), the existing category is reused, not duplicated. `is_new_category` flag stays `false` in that case.
- 3 new tests in `test_pending_repo.py` covering `set_awaiting_new_cat`, `find_by_preview_msg_id`, and chat-isolation of `find_by_preview_msg_id`.

### Changed
- `_handle_new_category_name` strips trailing punctuation (`.,;!?`) from the supplied name. Whisper transcripts often end with a period — `«Сигареты.»` → `Сигареты`.
- `_maybe_handle_category_reply` helper unifies reply-detection for both `on_free_text` and `on_free_voice` handlers — single source of truth.
- `_build_preview_view(pid, ...)` — `pid` is now a required positional parameter, not an `Optional`. Forgetting to pass it previously produced keyboards with `callback_data="txc:ok:None"` and "bad callback" toasts on every click. The type signature now refuses construction without a valid id.

### Known limitations (deferred to v_0.12.0)
- AI sometimes classifies niche words (e.g. "стики" — IQOS heatsticks) as `Прочее` instead of `Сигареты` even after the user has corrected the same word before. Llama-3.3 only sees the chat's category list, not the chat's *history of mappings*. The v_0.11.0 picker provides a one-click fix; v_0.12.0 will enrich the AI prompt with `(item_note → category)` pairs from the chat's past transactions so the model learns from previous corrections.

## [v_0.10.0] - 2026-06-07
### Added
- `migrations/005_pending_extractions.sql` — new `pending_extractions` table (`id`, `chat_id` FK CASCADE, `preview_msg_id`, `raw_text`, `transactions` JSON TEXT, `source`, `confidence`, `created_at`) with indexes on `chat_id` and `created_at`.
- `wallet/storage/pending_repo.py` — create/get/set_preview_msg_id/update_transactions/delete/delete_older_than. Frozen `PendingExtraction` dataclass in `domain/models.py`.
- Startup GC: `__main__` purges pending rows older than 24h after migrations run, so orphans from a previous crash or shutdown don't accumulate forever.
- 10 new tests in `tests/test_pending_repo.py` covering CRUD, two-rows-coexist, chat-cascade-deletes-pending, GC, idempotent delete.

### Changed
- Parallel intake: `text.py` no longer uses a chat-level FSM state (`ConfirmExtracted` removed). Each free-text / voice preview now gets its own row in `pending_extractions`; callbacks carry the row id (`txc:ok:<id>` / `txc:no:<id>` / `txc:lump:<id>:<tx_idx>`). Multiple previews can be open at the same time and confirmed/cancelled in any order — important for the "voice messages one after another while walking through a market" flow.
- Confirm-OK is race-safe: handler deletes the pending row before processing; double-click on `✅` results in a single set of transactions and a "Уже обработано" toast on the second click.
- Previews survive bot restarts: state lives in SQLite, not aiogram MemoryStorage. After a crash + restart, the buttons under an old preview still work as long as the row is younger than 24h.

### Removed
- `ConfirmExtracted` StatesGroup from `telegram/states.py` (unused).
- `on_input_during_confirm` handler that blocked further text/voice while a preview was waiting — no longer needed with per-message state.

## [v_0.9.2] - 2026-06-07
### Changed
- `_render_today_block`: split the "📍 Сегодня: потрачено X / план Y UAH" line into two — "потрачено X" and "/ план Y UAH" on separate lines. On narrow phones the previous one-line version still wrapped in the middle of "план"; explicit line break controls where the break happens on every client.

## [v_0.9.1] - 2026-06-07
### Changed
- `/balance`, `/month` cycle header: insert a newline between "цикл" and the date range so the date doesn't word-wrap in the middle on narrow phone screens (iPhone 8 and similar). Date pair stays on its own line.
- `_render_budget_block`: split "Доступно: X UAH (доход Y − накопления Z)" into two lines so the parenthetical doesn't push the line over the mobile-screen width. Small wording tweak: "Потрачено (ежедневные)" → "Потрачено ежедневных".

## [v_0.9.0] - 2026-06-07
### Added
- `wallet/infra/secrets.py` — ctypes bindings to Windows `crypt32.dll`. `encrypt(bytes)` / `decrypt(bytes)` round-trip via DPAPI scope=CurrentUser. `SecretsError` for failures. Helper `parse_env_text(str)` for `KEY=value` files (handles quoted values, comments, blank lines, equals-in-values).
- `wallet.exe --encrypt-env [path]` — CLI mode. Reads plaintext `.env` (default: next to `wallet.exe`), encrypts via DPAPI, writes `.env.dpapi` next to it, shows result in a MessageBox. Skips the single-instance lock so the running bot doesn't interfere. Errors (missing file, encrypt failure) also surface via MessageBox.
- `tools/encrypt_env.py` — equivalent standalone Python script for the dev machine where Python is installed (no need to build an exe just to re-encrypt during a token rotation).
- `Config.load_config` now looks for `<env>.dpapi` next to the expected `.env` first. If present → decrypt → parse `KEY=value` → construct `Config(**values)`. Otherwise falls back to existing pydantic-settings plaintext path. On dev: keep plaintext `.env`. On prod: encrypt once, delete plaintext.
- README section "Protecting `.env` on shared machines" — flow for `--encrypt-env`, what DPAPI protects against (other Windows accounts, casual file-open) and what it does NOT (anyone who can log in as the same Windows user, including admins on the box).
- 8 new tests in `tests/test_secrets.py` covering env-text parser (quotes, comments, equals-in-values, whitespace) and DPAPI round-trip (skipped on non-Windows).

### Changed
- `.gitignore` adds `.env.dpapi` so the encrypted blob never accidentally enters git.

## [v_0.8.0] - 2026-06-07
### Added
- `wallet/infra/single_instance.py` — Windows named-mutex acquire. If another `wallet.exe` is already running, subsequent launches exit silently (the tray icon of the running instance is the only visible indicator). Uses `ctypes.WinDLL("kernel32", use_last_error=True)` and `GetLastError() == ERROR_ALREADY_EXISTS` to detect collisions.
- Informative russian `/start` welcome covering free-text/voice input, main commands and a pointer to `/help`. `/help` lists every command grouped (Ввод / Отчёты / Настройки / Разовые-vs-ежедневные).
- Admin extension: in the admin's private chat `/start` and `/help` append a `— Команды админа —` section with `/chats`, `/block`, `/unblock`, `/forget`.
- `/forget <chat_id>` admin command. Deletes the chat row from the DB; FK cascade drops its categories and transactions. Next time the same chat sends a message it goes through full registration again (pending → admin DM → approve).
- Decline button in the admin DM now actually means "forget" — deletes the chat row instead of marking it `blocked`. Approve / Decline / Block now have three distinct semantics.
- `Аренда` added to `DEFAULT_CATEGORIES`. Backfill seed (in `__main__._backfill_seed_categories`) is now idempotent on every startup — existing active chats will pick up newly-added default categories on next launch (only insert if missing by name).
- Unknown-command catcher: any `/foo` that no router consumes now answers "Не знаю такую команду. /help — список команд."
- `chat_repo.delete_by_tg_id` helper + tests covering FK cascade (categories and transactions disappear with the chat).
- Two new tests for the storage cascade, plus a regression-tightened fixture that turns on `PRAGMA foreign_keys = ON` so storage tests now match production behaviour.

### Changed
- Voice intake collapsed to a single message: instead of sending `🎙 Распознал: «...»` and then a preview as two messages, the recognized transcript is now prepended as the first line of the preview message.
- Approve flow no longer sends "Access granted" — it sends the full `/start` welcome immediately, so a newly-approved user doesn't have to type `/start` themselves.
- Initial "access restricted" reply for an unknown chat is now in Russian: "Доступ ограничен. Запрос отправлен администратору, дождись подтверждения."
- Preview keyboard simplified: removed the duplicate `🔄 Неверно` button. Only `✅ Подтвердить` + `❌ Отмена` remain. Cancel response text now covers both meanings ("Отменено. Если я распознал неверно — попробуй переформулировать или /add вручную").
- SYSTEM_PROMPT refined: `is_lump_sum=false` is now explicit for аренда жилья / ЖКХ / коммуналка / связь / подписки (regular monthly bills, not lump). New rule distinguishes Аренда (rent to landlord) from ЖКХ (utilities) — they're different cash flows. Two new few-shot examples for аренда and коммуналка.
- AuthMiddleware safety net: if the admin's own private chat ends up with status ≠ active (e.g. accidental self-block via `/block` or callback), the next message from the admin force-restores it to `active`. Prevents mortal lock-out.
- Admin self-lock guards: `/block <admin_id>`, `/forget <admin_id>`, and the Decline/Block callbacks targeting the admin's chat all reject the action with a clear message.
- PyInstaller spec extended with `collect_submodules('groq')` and `collect_submodules('google.genai')` so the new AI SDKs survive the `--onedir` freeze.
- README updated: stack mentions `google-genai` SDK, architecture covers pay-day cycle / lump-sum / daily-warning, new `Commands` section, executable size note bumped to ~60 MB.

## [v_0.7.0] - 2026-06-06
### Added
- Lump-sum expense classification — irregular large purchases (clothing, gadgets, repair, furniture, travel, instruments, gifts) no longer break the daily target. Their amount is amortized across the remaining days of the cycle: `current_target = (available − lump_total) / days_remaining`.
- Migration `004_transactions_lump_sum.sql`: `is_lump_sum INTEGER NOT NULL DEFAULT 0` column on `transactions`.
- `ParsedTransaction.is_lump_sum: bool = False` in AI schema; `SYSTEM_PROMPT` extended with classification rules and two new examples (nunchaki → Спорт, multi-item jacket+coffee).
- `transaction_repo.sum_lump_in_period` and `sum_today_non_lump` for budget-side aggregation.
- `MonthBudget.lump_total`, `available_for_daily`, `current_target(ref)` — dynamic per-day target.
- `today_position` and `check_today_spend` now ignore lump expenses when computing today's spend, and use `current_target` instead of static `target_day`.
- Inline `🔁` toggle button under AI/voice preview — one per expense row — lets the user flip between "разовая" and "ежедневная" before confirm. Preview re-renders inline, warning recalculates.
- Same toggle in `/add` manual flow: `🔁 Сделать разовой` button under "Сохранить".
- After AI/voice confirm, the persisted message now includes the `note` from the AI extraction (e.g. `Расход · Кафе · 150 UAH — кофе`), so the chat history actually says *what* was bought, not just the category.
- 7 new tests in `tests/test_storage_lump.py` (persistence, defaults, sum_lump_in_period, sum_today_non_lump) plus 4 budget tests for lump math (available_for_daily, current_target under different `ref`, build_cycle_budget pulling lump_total).
- 4 new lump-aware tests in `tests/test_spend_check.py` (lump excluded from today_spent, lump in cycle lowers target, today_position ignores lump).

### Changed
- `/balance` and `/month` budget block reworked: now shows `Доступно`, `Крупные в цикле` (only when >0), `К распределению`, `Потрачено (ежедневные)`, `Остаток`, and a single `Target/день × N дн.` line. Removed the old dual "план vs факт" lines — with dynamic `current_target` the static "plan" no longer carries weight.
- `check_today_spend` and `today_position` signatures gain a `ref: datetime | None` parameter so days-remaining math is testable without freezing the clock.
- AI preview per-expense marker block extended: `[новая категория, разовая]` / `[ежедневная]` etc.

## [v_0.6.0] - 2026-06-06
### Added
- `wallet/domain/budget.py`:
  - `SpendCheck` + `check_today_spend(conn, chat_id, tz, pay_day, *, new_amount)` — returns whether the new expense pushes today's total over `target_day`, with `today_spent`, `today_after`, `target_day`, `over`, `by`.
  - `TodayPosition` + `today_position(conn, chat_id, tz, pay_day)` — read-only "where do I stand today" snapshot: `today_spent`, `target_day`, `remaining` (signed), `over`.
- Inline over-budget warning in both intake paths, shown only when the new amount pushes today's expenses over `target_day`:
  - `/add` FSM confirm preview (only for `kind=expense`): `⚠ Сегодня уже потрачено X. После операции будет Y, таргет Z. Превышение: +N.`
  - AI text/voice preview: same warning, computed against the sum of all `expense` items in the parsed batch (income/saving rows don't trigger it).
- `/balance` and `/day` now include a "today" block at the bottom:
  - Under plan: `📍 Сегодня: потрачено X / план Y\nОсталось на сегодня: Z`
  - Over plan: `📍 Сегодня: потрачено X / план Y\n⚠ Превышение плана на N`
  - Suppressed entirely when `target_day == 0` (no income recorded → no plan to overspend).
- Nine unit tests in `tests/test_spend_check.py` covering: under target, over target, accumulation of today's expenses, zero-budget edge case, savings reducing target, pay-day cycle target length, and `today_position` paths (under / over / no target).

### Changed
- `transactions.py::on_amount_entered` now takes `conn` from DI to look up today's expenses for the warning block.

## [v_0.5.0] - 2026-06-05
### Added
- `wallet/telegram/routers/reports.py` — five commands available in any active chat:
  - `/day` — expenses today, grouped by category, sorted by total desc.
  - `/week` — expenses for the current ISO week (Mon→Mon in the chat's timezone).
  - `/month` — full overview of the current **budget cycle**, broken down by income / expense / saving categories, with a budget block at the bottom.
  - `/balance` — short budget block: available (income − savings) / spent / remaining / target per day (plan) / can-spend per day (fact) × days left.
  - `/setpayday <N|off>` — per-chat pay-day cutoff (1–31). `off` returns to calendar-month default, no argument shows the current setting and computed cycle window.
- `wallet/domain/budget.py` — `MonthBudget` immutable dataclass + `build_cycle_budget(conn, chat_id, tz, pay_day)`. Properties: `available`, `remaining`. Methods: `days_in_period`, `target_day`, `days_remaining(ref)`, `remaining_per_day(ref)`. Savings reduce `available`, expenses reduce `remaining` — encodes the "income 22k, save 7k → spendable 15k" rule from D-decisions.
- `infra/clock.py`:
  - `week_bounds_utc(tz_name)` — local Monday 00:00 → next Monday 00:00 in UTC.
  - `cycle_bounds_utc(tz_name, pay_day, ref=None)` — `pay_day=None` falls back to `month_bounds_utc`. Otherwise computes the active pay-day cycle: `(prev anchor day-after-pay_day)` → `(next anchor day-after-pay_day)`, picking sides based on whether today is past pay_day. Handles month-length clamping (pay_day=31 in February → cycle ends 1 March), year boundaries, and "today == pay_day" → still inside the closing cycle.
- `wallet/storage/transaction_repo.py`:
  - `sum_by_kind(conn, chat_id, start, end)` → `dict[kind, total]` for a period.
  - `aggregate_by_category(conn, chat_id, start, end, kind=None)` → `list[(category_name, kind, total)]`, JOIN on categories, sorted by total desc.
- Migration `003_chats_pay_day.sql` adds nullable `pay_day INTEGER` to `chats`. `chat_repo.set_pay_day(conn, chat_id, value)` for updates, `Chat` dataclass carries `pay_day: int | None`.
- 22 new tests in `tests/test_reports.py` covering `week_bounds_utc`, `sum_by_kind`, `aggregate_by_category`, all `MonthBudget` calculations (first day / mid-period / after period), `set_pay_day` persistence, and `cycle_bounds_utc` boundary cases (before/on/after pay-day, short-month clamp, year rollover, None fallback).

### Changed
- Router include order is now `admin → auth → transactions → reports → text → common`. Reports sit before text so report commands win priority against the free-text intake.

## [v_0.4.0] - 2026-06-05
### Added
- `wallet/ai/whisper_provider.py` — `GroqWhisperTranscriber` using `whisper-large-v3`. Sends audio as `("voice.ogg", bytes, "audio/ogg")`, returns plain transcript text. Maps `RateLimitError` / connection / timeout to `AIRateLimited`, generic `APIError` to `AIProviderError`.
- Voice handler in `wallet/telegram/routers/text.py` (`StateFilter(None) & F.voice`): downloads OGG via `bot.download(...)` into memory, runs through Whisper, echoes `🎙 Распознал: «...»`, then feeds the transcript into the shared intake pipeline. Rejects messages longer than `MAX_VOICE_SECONDS = 120`.
- `ConfirmExtracted.waiting` state now also rejects parallel voice messages (same hint handler stacked for `F.text` and `F.voice`).
- Five unit tests in `tests/test_whisper_provider.py` against a mocked GROQ client: plain-string transcript, whitespace stripping, object response with `.text` attr, missing `.text` → `AIBadResponse`, custom `lang_hint` propagation.

### Changed
- Extracted shared intake logic in `text.py` into `_run_intake_pipeline(message, text, state, conn, chat_record, extractor, source)`. Both text and voice handlers now share the same extract → filter → preview → confirm → write flow.
- `transaction_repo.create` is called with `source="voice"` for voice-originated transactions (previously always `"text"`); the confirm callback reads `source` out of FSM state.
- `WalletBot.__init__` now also requires a `TranscriptionProvider`; dispatcher injects it into handlers via `start_polling(..., transcriber=transcriber)`. `__main__.py` constructs `GroqWhisperTranscriber(api_key=cfg.groq_api_key)` next to the text extractor.

## [v_0.3.0] - 2026-06-05
### Added
- `wallet/ai/` package: `IntentExtractor` Protocol, pydantic schemas (`ChatContext`, `ParsedTransaction`, `ExtractedIntent`, `CategoryHint`), example-driven system prompt, and a small exception hierarchy (`AIProviderError` / `AIRateLimited` / `AIBadResponse`).
- GROQ Llama-3.3-70B provider (`ai/groq_provider.py`) using `response_format=json_object` with a single-shot retry that feeds the previous invalid JSON + validation error back to the model.
- Gemini 2.5 Flash provider (`ai/gemini_provider.py`) using the new `google-genai` SDK, with `response_schema=ExtractedIntent` and 429/5xx mapped to `AIRateLimited`.
- Provider router (`ai/router.py`) — `FallbackIntentExtractor` switches from primary to fallback on `AIRateLimited` / `AIBadResponse` / `AIProviderError`. Wired in `__main__.py` as GROQ primary + Gemini fallback.
- Free-text intake router (`wallet/telegram/routers/text.py`) — for active chats, any non-command text runs through the extractor → preview (✅ Подтвердить / 🔄 Неверно / ❌ Отмена) → write via `transaction_repo`. Handles multi-transaction messages, auto-creates new categories on `is_new_category=true` (un-archiving if needed), surfaces `clarification_needed` when AI is unsure, caps input at 500 chars.
- `ConfirmExtracted` FSM state. While the user is in this state, additional free text gets a hint to use the inline buttons or `/cancel`; the existing `/cancel` from transactions router clears the state.
- Eight unit tests in `tests/test_ai_router.py` covering router fallback paths (rate-limited / bad response / provider error / both fail), TZ-aware datetime validation, and full payload round-trip.

### Changed
- `WalletBot.__init__` now requires an `IntentExtractor`; dispatcher injects it into handlers via `start_polling(..., extractor=extractor)` (same DI pattern as `conn`).
- Router include order is now `admin → auth → transactions → text → common`. `text` sits before `common` so the catch-all echo doesn't swallow free text, and inside `transactions` FSM (e.g. `/add` waiting_amount) state-bound handlers still match first.
- Replaced `google-generativeai` (deprecated by Google) with `google-genai>=1.0` in `pyproject.toml` / `requirements.txt`. Venv rebuilt from scratch — orphaned transitive deps (`google-api-python-client`, `google-ai-generativelanguage`, `proto-plus`, `httplib2`, `grpcio`, etc.) gone; install footprint shrunk from ~67 to 50 packages.
- Gemini default model bumped from `gemini-2.0-flash` to `gemini-2.5-flash`: the older one returns `429 limit:0` on the project's free tier.
- Dropped `Field(gt=0)` from `ParsedTransaction.amount` and `Field(ge=0.0, le=1.0)` from `ExtractedIntent.confidence` — Gemini's schema converter rejects OpenAPI `exclusiveMinimum`/`maximum`. Validation moved into the pipeline: transactions with `amount <= 0` are filtered out before showing the preview.

## [v_0.2.0] - 2026-06-05
### Added
- Migration `002_categories_transactions.sql`: `categories` (per-chat with `UNIQUE(chat_id, name)`, `is_archived` flag, `kind` ∈ income/expense/saving) and `transactions` (per-chat with `category_id` FK, `amount` REAL, `kind`, `occurred_at` UTC, `source` ∈ text/voice/receipt/manual, plus `raw_input`, `ai_confidence`, `added_by_tg_user_id` audit fields). Indexed `transactions(chat_id, occurred_at)` for upcoming period queries.
- `wallet/storage/{category_repo,transaction_repo}.py` — function-style repositories returning `Category` / `Transaction` frozen dataclasses (added to `wallet/domain/models.py`).
- `wallet/storage/seed.py` — `DEFAULT_CATEGORIES` (13 entries: 3 income, 9 expense, 1 saving) and idempotent `seed_categories_for_chat(conn, chat_id)`.
- Seed hook in approval flow: `auth:approve` callback now seeds default categories for the freshly-approved chat. Admin's auto-bootstrapped chat is seeded inside the middleware right after `ensure_admin_chat`.
- Self-healing startup step `_backfill_seed_categories(conn)` in `__main__.py` — iterates active chats and seeds any that have zero categories. Fixes DBs that were created before this stage (idempotent for everything else).
- `wallet/telegram/states.py` + `wallet/telegram/routers/transactions.py` — `/add` FSM command. Flow: pick kind (`💰 Доход / 💸 Расход / 🐷 Накопление`) → pick category from chat's categories (filtered by chosen kind, 2 per row) → enter amount as free text (accepts `.` and `,` as decimal separator, rejects zero/negative, rejects messages starting with `/` to let other commands through) → confirm preview with currency from chat → write to DB. `/cancel` and `❌ Отмена` callback exit FSM at any step.
- Eight new unit tests in `tests/test_storage.py` covering category CRUD, archived filtering, `UNIQUE(chat_id, name)` constraint, seed idempotency, transaction create, and period/kind filtering.

### Changed
- `WalletBot` includes routers in order admin → auth → transactions → common. Order matters: transactions router has FSM-state-bound handlers that must see updates before the `common` catch-all echo can swallow them.
- Tests `test_migrations_apply_once` and `test_migrations_idempotent_on_second_run` now derive the expected version from the actual migration files (instead of a hard-coded `1`), so they survive future migrations without edits.
### Added
- Storage layer with stdlib `sqlite3` and a migration runner driven by a `schema_version` table. Initial schema (`wallet/migrations/001_init.sql`): `chats` (telegram_chat_id, kind, title, status, currency, timezone, audit timestamps) and `telegram_users` (audit-only profile info). Connection opens with `check_same_thread=False`, `journal_mode=WAL`, and `foreign_keys=ON`.
- `wallet/storage/{chat_repo,user_repo}.py` — thin function-style repositories returning frozen dataclasses from `wallet/domain/models.py`. `chat_repo.ensure_admin_chat` is idempotent and bootstraps the admin's private chat as `active`.
- `AuthMiddleware` (`wallet/telegram/middlewares/auth.py`) — outer middleware on the dispatcher. Treats `telegram_chat_id` as the tenant key: unknown chats are auto-created as `pending` and the bot DMs the admin an access request, `pending` and `blocked` chats are silently ignored, and the admin's own private chat is bootstrapped as `active` lazily on first contact.
- `wallet/services/auth_service.py` — composes the admin's access-request DM: text block plus an inline keyboard (`🟢 Принять / 🟡 Отклонить / 🔴 Заблокировать`) with `auth:<action>:<chat_id>` callback data.
- `wallet/telegram/routers/auth.py` — callback router handling `auth:approve|decline|block`. Approval also pings the originating chat with "Access granted"; decline and block are silent.
- `wallet/telegram/routers/admin.py` — admin commands `/chats`, `/block <chat_id>`, `/unblock <chat_id>`, scoped to the admin's private chat via an `F.chat.id == admin_id` filter. `/chats` renders one block per chat with status icons (🟢🟡🔴), `tg://user?id=...` clickable links for private chats, and chat_id wrapped in `<code>` for tap-to-copy.
- Twelve unit tests in `tests/test_storage.py` covering migration idempotency, user upsert, chat status transitions, and listing filters.
- `tzdata` added to runtime dependencies — required for `zoneinfo` on Windows where the system tzdb is missing.

### Changed
- Echo handler moved from the Dispatcher itself into a dedicated `common` router. Previously the dispatcher-level `@dp.message()` catch-all consumed every update before any included child router (admin, auth) got a chance to match commands like `/chats` — symptom: the bot echoed `"/chats"` back as a plain message.
- `WalletBot.__init__` now requires a `sqlite3.Connection`; the dispatcher injects `conn` into handlers via `start_polling(..., conn=conn)` kwargs (aiogram 3 dependency injection).
- `wallet.spec` bundles `src/wallet/migrations/*.sql` via the `datas` list so the migration runner works inside the PyInstaller `--onedir` distribution.

## [v_0.0.0] - 2026-06-04
### Init
- Initial project skeleton: `wallet` package in src-layout, `pyproject.toml` with runtime + dev deps (aiogram 3.x, pystray, Pillow, GROQ, google-generativeai, pydantic-settings, tzdata, PyInstaller, pytest), `wallet.spec` for PyInstaller.
- Tray-first UX (`wallet/tray.py`): `pystray.Icon` runs on the main thread; the bot lives in a daemon thread with its own `asyncio` loop. Menu exposes `Bot: Running` (status), `Open logs`, `Open data folder`, `Exit`. Exit cancels the polling task via `asyncio.run_coroutine_threadsafe` so `bot.session.close()` returns immediately instead of waiting up to 30 s for the in-flight long-poll request to drain.
- Infrastructure: `wallet/infra/paths.py` resolves the project root relative to the exe (`sys._MEIPASS`) or to the source tree, and exposes `data_dir` / `logs_dir` / `icon_path` / `env_path` as a frozen dataclass. `wallet/infra/log.py` wires a `RotatingFileHandler` (5 MB × 3) plus an optional stdout mirror when running from source. `wallet/infra/clock.py` provides TZ-aware day / month boundaries via `zoneinfo`.
- Config (`wallet/config.py`): `pydantic-settings` reads `.env` next to the executable (or the project root in dev) and validates the four required keys (`TELEGRAM_BOT_TOKEN`, `TELEGRAM_ADMIN_ID`, `GROQ_API_KEY`, `GOOGLE_AI_STUDIO_API_KEY`).
- Telegram (`wallet/telegram/bot.py`): minimal aiogram 3.x echo bot (`/start` + free-text echo). Placeholder until Stage 1 (authorization).
- Build: `wallet.spec` produces `dist/wallet/` (~8.5 MB launcher + `_internal/` bundle). `console=False`, custom `icon.ico`, `tzdata` and `certifi` data files collected via `PyInstaller.utils.hooks.collect_data_files`, hidden imports include `pystray._win32` and `PIL.Image`.
