# Wallet Telegram Bot

A Python bot for tracking personal and family budgets through Telegram. Understands free-form text ("got salary 22000 grn", "bought bread for 40 grn"), voice messages, and receipt photos/PDFs. Runs locally on Windows as a system-tray application.

## Important Notes

> ⚠️ Disclaimer: This project is for personal home use.
> - Designed for a single household — the admin manually whitelists every chat from a Telegram DM. There is no public sign-up flow.
> - Each Telegram chat (private OR group) is an independent budget. A group containing the bot is a shared budget for that group; private chats are personal. There is no cross-chat sharing or "user wallet" hierarchy — if you and your family want a shared budget, you add the bot to a group together.
> - All AI processing (Whisper STT, gpt-oss text intent, Gemini receipt parsing) goes through external APIs (GROQ + Google AI Studio). Voice clips, message text, and receipt images leave the local machine. Acceptable for personal/family use, not intended for sensitive third-party data.
> - The bot must have **privacy mode disabled** in `@BotFather` (`/setprivacy` → Disable). Otherwise in groups it only sees messages starting with a command, and free-text transactions like "bought milk 76 grn" are invisible to it.

#### Stack:

- [Python 3.13](https://www.python.org/downloads/)
- [aiogram 3.x](https://pypi.org/project/aiogram/) — Telegram framework (async)
- [SQLite](https://www.sqlite.org/) via stdlib `sqlite3` — single-file local database
- [GROQ](https://groq.com/) — Whisper Large v3 for voice transcription, gpt-oss-120b for text intent extraction
- [Google AI Studio (Gemini)](https://aistudio.google.com/) — `google-genai` SDK; Gemini 2.5 Flash as text-intent fallback and for receipt photo/PDF parsing
- [pystray](https://pypi.org/project/pystray/) + [Pillow](https://pypi.org/project/pillow/) — system tray icon and locally rendered charts
- [PyInstaller](https://www.pyinstaller.org/) — executable packaging
- [pytest](https://pytest.org/) + [ruff](https://docs.astral.sh/ruff/) — tests and lint, run by GitHub Actions on every push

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

- **Tray-only UI**: when launched the bot puts an icon into the system tray (no console window in the built `.exe`). Right-click the icon → `Exit` to gracefully stop polling and quit. The menu also exposes `Open logs` and `Open data folder` for quick access to runtime files.
- **Chat as tenant**: the primary key for every budget is `telegram_chat_id`. Private chat = one budget, group chat = a separate independent budget. The bot never tries to roll up data across chats. Authorization is per-chat, not per-user.
- **AI behind interface**: text intent extraction, voice transcription, and receipt parsing live behind `Protocol`-based interfaces in `wallet/ai/`. Switching providers (GROQ ↔ Gemini ↔ whatever comes next) is a config change, not a refactor.
- **AI failures**: GROQ is the primary text provider with Gemini as fallback. Transient errors (overload, rate limit, network) are retried with 3 / 5 / 7 second pauses before the user is asked to try again. If a service fails for good (model removed, key rejected), the admin gets a DM about it at most once a day.
- **Perpetual wallet**: the wallet balance is the sum of everything ever recorded (income − expenses − savings + savings withdrawals), so whatever is left at the end of a cycle carries over by itself. Savings are tracked as a separate jar and never count as spendable money.
- **Confirm before commit**: anything the bot extracts from voice or free text is shown back as a preview with inline buttons. Nothing is written to the database until the user confirms — the AI is treated as suggesting, not deciding.
- **Budget cycle vs calendar month**: each chat can set a `pay_day` (e.g. `15` if salary lands by the 15th). All budget math then runs over the salary-to-salary cycle, not the calendar month. `pay_day = NULL` falls back to the calendar month.
- **One-off (lump-sum) expenses**: irregular large purchases — clothing, gadgets, repair, travel, instruments — get flagged `is_lump_sum=true` by the AI (and toggled by the user with an inline `🔁` button). Lump expenses don't trip the daily-spend warning; instead their amount is amortized across the remaining days of the cycle (target/day shrinks accordingly).
- **Daily warning**: the AI/manual preview shows `⚠ Превышение` if the new expense pushes today's non-lump total over `target/day`. `/balance` and `/day` also include a permanent "📍 Сегодня" block showing today's position against the daily plan.
- **Rotating logs**: stdlib `logging.RotatingFileHandler` writes to `logs/wallet.log` (≤ 5 MB, up to 3 backups → capped at ~20 MB on disk). Each launch is marked with `--- session started ... ---`. When running from source, logs are also mirrored to stdout.

## Local Developing

All commands run from the project root (`wallet-bot/`).

1. Create and activate a virtual environment:
   ```bash
   python -m venv venv
   .\venv\Scripts\activate
   ```

2. Install dependencies (runtime + dev tools) and register the `wallet` package as editable:
   ```bash
   pip install --upgrade pip
   pip install -e .[dev]
   ```

3. Copy `.env.example` to `.env` and fill in the four required values:
   - `TELEGRAM_BOT_TOKEN` — from [@BotFather](https://t.me/BotFather)
   - `TELEGRAM_ADMIN_ID` — your numeric Telegram user id ([@userinfobot](https://t.me/userinfobot) returns it)
   - `GROQ_API_KEY` — https://console.groq.com/keys
   - `GOOGLE_AI_STUDIO_API_KEY` — https://aistudio.google.com/app/apikey

4. Run from source:
   ```bash
   python -m wallet
   ```

   A tray icon appears (green with `₴`). Logs are written to `logs/wallet.log` next to the project root and also mirrored to stdout. Add `--debug` to also write a detailed trace of every update and API call to `logs/wallet.debug.log`.

5. Run the tests and the linter:
   ```bash
   python -m pytest
   ruff check .
   ```

## Creating an Executable

1. Build with PyInstaller:
   ```bash
   pyinstaller wallet.spec
   ```

2. The build produces `dist/wallet/` — a folder containing `wallet.exe` and an `_internal/` directory with bundled deps. Total size around 60 MB (AI SDKs are heavy). This is the `--onedir` distribution.

3. To deploy on a clean machine: copy the whole `dist/wallet/` folder, drop a populated `.env` next to `wallet.exe`, then double-click the exe. The tray icon appears and the bot starts polling. The exe runs without a visible console window — all output goes to `logs/wallet.log` next to the executable. The SQLite database (`data/wallet.db`) is created on first launch in the same folder.

## Protecting `.env` on shared machines

If the machine has other user accounts and you don't want them to be able to open `.env` and read the bot token / API keys, encrypt it with Windows DPAPI:

```cmd
wallet.exe --encrypt-env
```

This reads the plaintext `.env` next to `wallet.exe`, writes `.env.dpapi` (an opaque binary blob bound to the current Windows user account + machine), and shows a confirmation dialog. After that:

1. Manually delete the plaintext `.env`.
2. Launch `wallet.exe` normally. On startup `Config.load_config` prefers `.env.dpapi` over `.env` — the bot decrypts in memory via the same DPAPI key.

Caveats:
- The blob is bound to the **Windows user + machine** that ran `--encrypt-env`. Copying `.env.dpapi` to another user / another PC won't work — bot will refuse to start with a "re-run --encrypt-env" hint. Re-run the encryption step there.
- DPAPI protects against *other* user accounts on the same machine reading the file. It does **not** protect against an attacker who can log in as your own Windows user (any process under that user — including the bot — can decrypt). Don't treat this as a substitute for not running on an untrusted machine.
- During development you can keep using plaintext `.env`; if `.env.dpapi` is absent, the bot falls back to the plain file.

## License

See the [LICENSE](./LICENSE) file.
