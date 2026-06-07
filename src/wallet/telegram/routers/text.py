import json
import sqlite3
from io import BytesIO

from aiogram import Bot, F, Router
from aiogram.filters import StateFilter
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from wallet.ai.interfaces import (
    AIBadResponse,
    AIProviderError,
    AIRateLimited,
    IntentExtractor,
    TranscriptionProvider,
)
from wallet.ai.schemas import CategoryHint, ChatContext, ParsedTransaction
from wallet.domain.models import Chat, TransactionSource
from wallet.domain.budget import check_today_spend
from wallet.infra.clock import now_utc
from wallet.infra.log import get_logger
from wallet.storage import category_repo, pending_repo, transaction_repo

logger = get_logger("router.text")

router = Router(name="text")

_KIND_LABELS = {
    "income": "💰 Доход",
    "expense": "💸 Расход",
    "saving": "🐷 Накопление",
}

MAX_INPUT_CHARS = 500
MAX_VOICE_SECONDS = 120


@router.message(StateFilter(None), F.text & ~F.text.startswith("/"))
async def on_free_text(
    message: Message,
    conn: sqlite3.Connection,
    chat_record: Chat,
    extractor: IntentExtractor,
) -> None:
    text = (message.text or "").strip()
    if not text:
        return
    if len(text) > MAX_INPUT_CHARS:
        await message.reply(
            f"Слишком длинно ({len(text)} симв.). Опиши покупки покороче."
        )
        return
    await _run_intake_pipeline(
        message, text, conn, chat_record, extractor, source="text"
    )


@router.message(StateFilter(None), F.voice)
async def on_free_voice(
    message: Message,
    conn: sqlite3.Connection,
    chat_record: Chat,
    extractor: IntentExtractor,
    transcriber: TranscriptionProvider,
    bot: Bot,
) -> None:
    voice = message.voice
    if voice is None or not voice.file_id:
        return
    if voice.duration and voice.duration > MAX_VOICE_SECONDS:
        await message.reply(
            f"Голосовое слишком длинное ({voice.duration}с, лимит {MAX_VOICE_SECONDS}с). "
            "Запиши покороче."
        )
        return

    try:
        buf = BytesIO()
        await bot.download(voice, destination=buf)
        buf.seek(0)
        audio = buf.read()
    except Exception:
        logger.exception("voice download failed chat=%s", chat_record.id)
        await message.reply("Не получилось скачать голосовое. Попробуй ещё раз.")
        return

    try:
        transcript = await transcriber.transcribe(audio, mime="audio/ogg")
    except AIRateLimited:
        await message.reply("Whisper занят. Попробуй через минуту или напиши текстом.")
        return
    except (AIBadResponse, AIProviderError):
        logger.exception("whisper failed chat=%s", chat_record.id)
        await message.reply("Не получилось распознать голос. Попробуй текстом.")
        return

    if not transcript:
        await message.reply("Не расслышал. Попробуй ещё раз чётче или текстом.")
        return

    await _run_intake_pipeline(
        message, transcript, conn, chat_record, extractor,
        source="voice", intro=f"🎙 Распознал: «{transcript}»",
    )


@router.callback_query(F.data.startswith("txc:lump:"))
async def on_toggle_lump(
    callback: CallbackQuery,
    conn: sqlite3.Connection,
    chat_record: Chat,
) -> None:
    try:
        _, _, pid_str, idx_str = (callback.data or "").split(":", 3)
        pid = int(pid_str)
        idx = int(idx_str)
    except (ValueError, IndexError):
        await callback.answer("bad callback", show_alert=True)
        return

    pending = pending_repo.get_by_id(conn, pid)
    if pending is None or pending.chat_id != chat_record.id:
        await callback.answer("Уже обработано")
        return

    try:
        tx_dicts = json.loads(pending.transactions_json)
    except json.JSONDecodeError:
        logger.exception("corrupt pending row id=%s", pid)
        await callback.answer("Ошибка данных", show_alert=True)
        return

    if not (0 <= idx < len(tx_dicts)):
        await callback.answer("out of range", show_alert=True)
        return

    current = bool(tx_dicts[idx].get("is_lump_sum", False))
    tx_dicts[idx]["is_lump_sum"] = not current
    pending_repo.update_transactions(conn, pid, json.dumps(tx_dicts))

    items = [ParsedTransaction.model_validate(d) for d in tx_dicts]
    warning = _compute_warning(items, conn, chat_record)
    preview = _render_preview(items, chat_record.currency, pending.confidence, warning)
    kb = _build_confirm_keyboard(items, pid)
    if callback.message is not None:
        try:
            await callback.message.edit_text(preview, reply_markup=kb)
        except Exception:
            pass
    await callback.answer("Тип переключён")


@router.callback_query(F.data.startswith("txc:ok:"))
async def on_confirm_ok(
    callback: CallbackQuery,
    conn: sqlite3.Connection,
    chat_record: Chat,
) -> None:
    try:
        pid = int((callback.data or "").split(":", 2)[2])
    except (ValueError, IndexError):
        await callback.answer("bad callback", show_alert=True)
        return

    pending = pending_repo.get_by_id(conn, pid)
    if pending is None or pending.chat_id != chat_record.id:
        await callback.answer("Уже обработано")
        return

    if not pending_repo.delete(conn, pid):
        await callback.answer("Уже обработано")
        return

    try:
        tx_dicts = json.loads(pending.transactions_json)
    except json.JSONDecodeError:
        logger.exception("corrupt pending row id=%s", pid)
        await callback.answer("Ошибка данных", show_alert=True)
        return

    added_by = callback.from_user.id if callback.from_user else None
    saved: list[tuple[str, float, str, bool, str | None]] = []
    for raw_tx in tx_dicts:
        try:
            t = ParsedTransaction.model_validate(raw_tx)
        except Exception:
            logger.exception("invalid transaction dict in pending: %r", raw_tx)
            continue

        cat = _get_or_create_category(conn, chat_record.id, t)
        if cat is None:
            continue

        tx = transaction_repo.create(
            conn,
            chat_id=chat_record.id,
            category_id=cat.id,
            amount=t.amount,
            kind=t.kind,
            source=pending.source,
            occurred_at=t.occurred_at,
            raw_input=pending.raw_text,
            added_by_tg_user_id=added_by,
            is_lump_sum=t.is_lump_sum,
        )
        saved.append((t.kind, t.amount, cat.name, t.is_lump_sum, t.note))
        logger.info(
            "ai-tx created id=%s chat_db_id=%s kind=%s amount=%s category=%s "
            "source=%s lump=%s",
            tx.id, chat_record.id, tx.kind, tx.amount, cat.name,
            pending.source, t.is_lump_sum,
        )

    if not saved:
        if callback.message is not None:
            await callback.message.edit_text("Ничего не сохранено.", reply_markup=None)
        await callback.answer()
        return

    summary = "\n".join(
        f"{_KIND_LABELS[k]} · {name}{' [разовая]' if is_lump else ''} · "
        f"{amt:.2f} {chat_record.currency}"
        f"{' — ' + note if note else ''}"
        for k, amt, name, is_lump, note in saved
    )
    if callback.message is not None:
        await callback.message.edit_text(
            f"✅ Записано {len(saved)}:\n\n{summary}", reply_markup=None
        )
    await callback.answer("Записано")


@router.callback_query(F.data.startswith("txc:no:"))
async def on_confirm_no(
    callback: CallbackQuery,
    conn: sqlite3.Connection,
    chat_record: Chat,
) -> None:
    try:
        pid = int((callback.data or "").split(":", 2)[2])
    except (ValueError, IndexError):
        await callback.answer("bad callback", show_alert=True)
        return

    pending = pending_repo.get_by_id(conn, pid)
    if pending is not None and pending.chat_id == chat_record.id:
        pending_repo.delete(conn, pid)

    if callback.message is not None:
        try:
            await callback.message.edit_text(
                "Отменено. Если я распознал неверно — попробуй переформулировать "
                "или /add вручную.",
                reply_markup=None,
            )
        except Exception:
            pass
    await callback.answer("Отменено")


async def _run_intake_pipeline(
    message: Message,
    text: str,
    conn: sqlite3.Connection,
    chat_record: Chat,
    extractor: IntentExtractor,
    source: TransactionSource,
    intro: str | None = None,
) -> None:
    cats = category_repo.list_for_chat(conn, chat_record.id)
    ctx = ChatContext(
        now_utc=now_utc(),
        timezone=chat_record.timezone,
        currency=chat_record.currency,
        categories=[CategoryHint(name=c.name, kind=c.kind) for c in cats],
    )
    try:
        result = await extractor.extract(text, ctx)
    except AIRateLimited:
        await message.reply("AI-провайдер занят. Попробуй через минуту.")
        return
    except (AIBadResponse, AIProviderError):
        logger.exception("AI provider failed for chat=%s", chat_record.id)
        await message.reply("Не получилось разобрать. Попробуй переформулировать или /add.")
        return

    valid = [t for t in result.transactions if t.amount > 0]
    if not valid:
        if result.clarification_needed:
            await message.reply(result.clarification_needed)
        return

    tx_dicts = [t.model_dump(mode="json") for t in valid]
    pending = pending_repo.create(
        conn,
        chat_id=chat_record.id,
        raw_text=text,
        transactions_json=json.dumps(tx_dicts),
        source=source,
        confidence=float(result.confidence),
    )

    warning = _compute_warning(valid, conn, chat_record)
    preview = _render_preview(valid, chat_record.currency, result.confidence, warning)
    if intro:
        preview = f"{intro}\n\n{preview}"
    kb = _build_confirm_keyboard(valid, pending.id)
    sent = await message.reply(preview, reply_markup=kb)
    pending_repo.set_preview_msg_id(conn, pending.id, sent.message_id)


def _compute_warning(
    items: list[ParsedTransaction], conn: sqlite3.Connection, chat: Chat
) -> str | None:
    expense_daily = sum(
        t.amount for t in items if t.kind == "expense" and not t.is_lump_sum
    )
    if expense_daily <= 0:
        return None
    check = check_today_spend(
        conn, chat.id, chat.timezone, chat.pay_day, new_amount=expense_daily
    )
    if not check.over:
        return None
    return (
        f"⚠ Сегодня уже потрачено {check.today_spent:.2f} {chat.currency}. "
        f"После операции будет {check.today_after:.2f}, "
        f"таргет {check.target_day:.2f}. Превышение: +{check.by:.2f}."
    )


def _build_confirm_keyboard(
    items: list[ParsedTransaction], pid: int
) -> InlineKeyboardMarkup:
    rows = [[
        InlineKeyboardButton(text="✅ Подтвердить", callback_data=f"txc:ok:{pid}"),
        InlineKeyboardButton(text="❌ Отмена", callback_data=f"txc:no:{pid}"),
    ]]
    for idx, t in enumerate(items):
        if t.kind != "expense":
            continue
        if t.is_lump_sum:
            label = f"🔁 «{_short(t)}» → ежедневная"
        else:
            label = f"🔁 «{_short(t)}» → разовая"
        rows.append([
            InlineKeyboardButton(text=label, callback_data=f"txc:lump:{pid}:{idx}")
        ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _short(t: ParsedTransaction) -> str:
    text = t.note or t.category_name
    return text if len(text) <= 20 else text[:18] + "…"


def _render_preview(
    items: list[ParsedTransaction],
    currency: str,
    confidence: float,
    warning: str | None = None,
) -> str:
    lines = ["Распознал, подтверди:\n"]
    total = 0.0
    for t in items:
        flags = []
        if t.is_new_category:
            flags.append("новая категория")
        if t.kind == "expense":
            flags.append("разовая" if t.is_lump_sum else "ежедневная")
        marker = f" [{', '.join(flags)}]" if flags else ""
        note = f" — {t.note}" if t.note else ""
        lines.append(
            f"{_KIND_LABELS[t.kind]} · {t.category_name}{marker} · "
            f"{t.amount:.2f} {currency}{note}"
        )
        total += t.amount
    if len(items) > 1:
        lines.append(f"\nИтого: {total:.2f} {currency}")
    if confidence < 0.7:
        lines.append(f"\n⚠ Уверенность: {int(confidence * 100)}%")
    if warning:
        lines.append("")
        lines.append(warning)
    return "\n".join(lines)


def _get_or_create_category(
    conn: sqlite3.Connection, chat_db_id: int, t: ParsedTransaction
):
    existing = category_repo.get_by_name(conn, chat_db_id, t.category_name)
    if existing is not None:
        if existing.kind != t.kind:
            logger.warning(
                "category kind mismatch: db=%s ai=%s, using db's",
                existing.kind, t.kind,
            )
        if existing.is_archived:
            category_repo.set_archived(conn, existing.id, False)
            existing = category_repo.get_by_id(conn, existing.id)
        return existing
    return category_repo.create(conn, chat_db_id, t.category_name, t.kind)
