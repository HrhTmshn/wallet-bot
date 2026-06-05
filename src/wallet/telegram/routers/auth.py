import sqlite3

from aiogram import Bot, F, Router
from aiogram.types import CallbackQuery

from wallet.infra.log import get_logger
from wallet.storage import chat_repo, seed

logger = get_logger("router.auth")

router = Router(name="auth")

_ACTION_TO_STATUS = {
    "approve": "active",
    "decline": "blocked",
    "block": "blocked",
}


@router.callback_query(F.data.startswith("auth:"))
async def on_auth_action(
    callback: CallbackQuery,
    bot: Bot,
    conn: sqlite3.Connection,
) -> None:
    parts = (callback.data or "").split(":", 2)
    if len(parts) != 3:
        await callback.answer("Invalid callback data", show_alert=True)
        return
    _, action, chat_id_str = parts
    try:
        target_chat_id = int(chat_id_str)
    except ValueError:
        await callback.answer("Invalid chat id", show_alert=True)
        return

    new_status = _ACTION_TO_STATUS.get(action)
    if new_status is None:
        await callback.answer(f"Unknown action: {action}", show_alert=True)
        return

    chat = chat_repo.set_status(conn, target_chat_id, new_status)  # type: ignore[arg-type]
    if chat is None:
        await callback.answer(f"Chat {target_chat_id} not found", show_alert=True)
        return

    if action == "approve":
        inserted = seed.seed_categories_for_chat(conn, chat.id)
        if inserted:
            logger.info("seeded %d default categories for chat_id=%s", inserted, target_chat_id)
        try:
            await bot.send_message(
                target_chat_id, "Access granted. You can use the bot now."
            )
        except Exception:
            logger.exception("failed to notify approved chat %s", target_chat_id)

    if callback.message is not None:
        suffix = {
            "approve": "✅ approved",
            "decline": "🚫 declined",
            "block": "⛔ blocked",
        }[action]
        try:
            original = callback.message.html_text or callback.message.text or ""
            await callback.message.edit_text(
                f"{original}\n\n— resolved: {suffix}",
                reply_markup=None,
                parse_mode="HTML",
            )
        except Exception:
            logger.exception("failed to edit admin DM after %s", action)

    await callback.answer(f"{action}: {target_chat_id}")
    logger.info("auth action=%s target_chat_id=%s admin_id=%s", action, target_chat_id, callback.from_user.id if callback.from_user else None)
