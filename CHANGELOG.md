# Changelog

## [v_0.1.0] - 2026-06-05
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
