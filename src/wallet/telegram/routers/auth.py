import sqlite3

from aiogram import Bot, F, Router
from aiogram.types import CallbackQuery

from wallet.infra.log import get_logger
from wallet.storage import chat_repo, seed
from wallet.telegram import menu
from wallet.telegram.routers.common import START_TEXT

logger = get_logger("router.auth")

router = Router(name="auth")

@router.callback_query(F.data.startswith("auth:"))
async def on_auth_action(
    callback: CallbackQuery,
    bot: Bot,
    conn: sqlite3.Connection,
    admin_id: int,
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

    if action in ("decline", "block") and target_chat_id == admin_id:
        await callback.answer("Нельзя заблокировать или забыть свой админ-чат.", show_alert=True)
        return

    if action == "approve":
        chat = chat_repo.set_status(conn, target_chat_id, "active")
        if chat is None:
            await callback.answer(f"Chat {target_chat_id} not found", show_alert=True)
            return
        inserted = seed.seed_categories_for_chat(conn, chat.id)
        if inserted:
            logger.info("seeded %d default categories for chat_id=%s", inserted, target_chat_id)
        # Publish the slash menu only now — hints stay hidden until approval.
        await menu.publish_for_chat(bot, conn, chat, admin_id)
        try:
            await bot.send_message(
                target_chat_id, START_TEXT, disable_notification=False
            )
        except Exception:
            logger.exception("failed to notify approved chat %s", target_chat_id)
        suffix = "✅ approved"
    elif action == "decline":
        deleted = chat_repo.delete_by_tg_id(conn, target_chat_id)
        if not deleted:
            await callback.answer(f"Chat {target_chat_id} not found", show_alert=True)
            return
        await menu.clear_for_chat(bot, target_chat_id)
        suffix = "🚫 declined (forgotten)"
    elif action == "block":
        chat = chat_repo.set_status(conn, target_chat_id, "blocked")
        if chat is None:
            await callback.answer(f"Chat {target_chat_id} not found", show_alert=True)
            return
        await menu.clear_for_chat(bot, target_chat_id)
        suffix = "⛔ blocked"
    else:
        await callback.answer(f"Unknown action: {action}", show_alert=True)
        return

    if callback.message is not None:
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
    logger.info("auth action=%s target_chat_id=%s admin_id=%s", action, target_chat_id, admin_id)
