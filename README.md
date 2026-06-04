# Wallet Telegram Bot

A Python bot for tracking personal and family budgets through Telegram. Understands free-form text ("got salary 22000 grn", "bought bread for 40 grn"), voice messages, and (planned) receipt photos. Runs locally on Windows as a system-tray application.

## Important Notes

> ⚠️ Disclaimer: This project is for personal home use.
> - Designed for a single household — the admin manually whitelists every chat from a Telegram DM. There is no public sign-up flow.
> - Each Telegram chat (private OR group) is an independent budget. A group containing the bot is a shared budget for that group; private chats are personal. There is no cross-chat sharing or "user wallet" hierarchy — if you and your family want a shared budget, you add the bot to a group together.
> - All AI processing (Whisper STT, Llama text intent, Gemini receipt parsing) goes through external APIs (GROQ + Google AI Studio). Voice clips, message text, and receipt images leave the local machine. Acceptable for personal/family use, not intended for sensitive third-party data.
> - The bot must have **privacy mode disabled** in `@BotFather` (`/setprivacy` → Disable). Otherwise in groups it only sees messages starting with a command, and free-text transactions like "bought milk 76 grn" are invisible to it.

#### Stack:

- [Python 3.13](https://www.python.org/downloads/)
- [aiogram 3.x](https://pypi.org/project/aiogram/) — Telegram framework (async)
- [SQLite](https://www.sqlite.org/) via stdlib `sqlite3` — single-file local database
- [GROQ](https://groq.com/) — Whisper Large v3 for voice transcription, Llama 3.3 for text intent extraction
- [Google AI Studio (Gemini)](https://aistudio.google.com/) — fallback for text intent, multimodal Gemini for receipts
- [pystray](https://pypi.org/project/pystray/) + [Pillow](https://pypi.org/project/pillow/) — system tray icon
- [PyInstaller](https://www.pyinstaller.org/) — executable packaging

## Architecture

- **Tray-only UI**: when launched the bot puts an icon into the system tray (no console window in the built `.exe`). Right-click the icon → `Exit` to gracefully stop polling and quit. The menu also exposes `Open logs` and `Open data folder` for quick access to runtime files.
- **Chat as tenant**: the primary key for every budget is `telegram_chat_id`. Private chat = one budget, group chat = a separate independent budget. The bot never tries to roll up data across chats. Authorization is per-chat, not per-user.
- **AI behind interface**: text intent extraction, voice transcription, and receipt parsing live behind `Protocol`-based interfaces in `wallet/ai/`. Switching providers (GROQ ↔ Gemini ↔ whatever comes next) is a config change, not a refactor.
- **Confirm before commit**: anything the bot extracts from voice or free text is shown back as a preview with inline buttons. Nothing is written to the database until the user confirms — the AI is treated as suggesting, not deciding.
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

   A tray icon appears (green with `₴`). Logs are written to `logs/wallet.log` next to the project root and also mirrored to stdout.

## Creating an Executable

1. Build with PyInstaller:
   ```bash
   pyinstaller wallet.spec
   ```

2. The build produces `dist/wallet/` — a folder containing `wallet.exe` (~8.5 MB) and an `_internal/` directory with bundled deps. This is the `--onedir` distribution.

3. To deploy on a clean machine: copy the whole `dist/wallet/` folder, drop a populated `.env` next to `wallet.exe`, then double-click the exe. The tray icon appears and the bot starts polling. The exe runs without a visible console window — all output goes to `logs/wallet.log` next to the executable.

## License

See the [LICENSE](./LICENSE) file.
