# Changelog

## [v_0.0.0] - 2026-06-04
### Init
- Initial project skeleton: `wallet` package in src-layout, `pyproject.toml` with runtime + dev deps (aiogram 3.x, pystray, Pillow, GROQ, google-generativeai, pydantic-settings, tzdata, PyInstaller, pytest), `wallet.spec` for PyInstaller.
- Tray-first UX (`wallet/tray.py`): `pystray.Icon` runs on the main thread; the bot lives in a daemon thread with its own `asyncio` loop. Menu exposes `Bot: Running` (status), `Open logs`, `Open data folder`, `Exit`. Exit cancels the polling task via `asyncio.run_coroutine_threadsafe` so `bot.session.close()` returns immediately instead of waiting up to 30 s for the in-flight long-poll request to drain.
- Infrastructure: `wallet/infra/paths.py` resolves the project root relative to the exe (`sys._MEIPASS`) or to the source tree, and exposes `data_dir` / `logs_dir` / `icon_path` / `env_path` as a frozen dataclass. `wallet/infra/log.py` wires a `RotatingFileHandler` (5 MB × 3) plus an optional stdout mirror when running from source. `wallet/infra/clock.py` provides TZ-aware day / month boundaries via `zoneinfo`.
- Config (`wallet/config.py`): `pydantic-settings` reads `.env` next to the executable (or the project root in dev) and validates the four required keys (`TELEGRAM_BOT_TOKEN`, `TELEGRAM_ADMIN_ID`, `GROQ_API_KEY`, `GOOGLE_AI_STUDIO_API_KEY`).
- Telegram (`wallet/telegram/bot.py`): minimal aiogram 3.x echo bot (`/start` + free-text echo). Placeholder until Stage 1 (authorization).
- Build: `wallet.spec` produces `dist/wallet/` (~8.5 MB launcher + `_internal/` bundle). `console=False`, custom `icon.ico`, `tzdata` and `certifi` data files collected via `PyInstaller.utils.hooks.collect_data_files`, hidden imports include `pystray._win32` and `PIL.Image`.
