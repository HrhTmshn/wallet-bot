import sqlite3
from io import BytesIO

from aiogram import Bot, F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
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
from wallet.domain.budget import SpendCheck, check_today_spend
from wallet.domain.models import Chat, TransactionSource
from wallet.infra.clock import now_utc
from wallet.infra.log import get_logger
from wallet.storage import category_repo, transaction_repo
from wallet.telegram.states import ConfirmExtracted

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
    state: FSMContext,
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
        message, text, state, conn, chat_record, extractor, source="text"
    )


@router.message(StateFilter(None), F.voice)
async def on_free_voice(
    message: Message,
    state: FSMContext,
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

    await message.reply(f"🎙 Распознал: «{transcript}»")
    await _run_intake_pipeline(
        message, transcript, state, conn, chat_record, extractor, source="voice"
    )


@router.message(ConfirmExtracted.waiting, F.text & ~F.text.startswith("/"))
@router.message(ConfirmExtracted.waiting, F.voice)
async def on_input_during_confirm(message: Message) -> None:
    await message.reply(
        "Сначала подтверди или отмени предыдущий ввод кнопками выше (или /cancel)."
    )


@router.callback_query(ConfirmExtracted.waiting, F.data == "txc:ok")
async def on_confirm_ok(
    callback: CallbackQuery,
    state: FSMContext,
    conn: sqlite3.Connection,
    chat_record: Chat,
) -> None:
    data = await state.get_data()
    tx_dicts = data.get("transactions") or []
    raw_text = data.get("raw_text") or ""
    source: TransactionSource = data.get("source") or "text"
    added_by = callback.from_user.id if callback.from_user else None

    saved: list[tuple[str, float, str]] = []
    for raw_tx in tx_dicts:
        try:
            t = ParsedTransaction.model_validate(raw_tx)
        except Exception:
            logger.exception("invalid transaction dict in state: %r", raw_tx)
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
            source=source,
            occurred_at=t.occurred_at,
            raw_input=raw_text,
            added_by_tg_user_id=added_by,
        )
        saved.append((t.kind, t.amount, cat.name))
        logger.info(
            "ai-tx created id=%s chat_db_id=%s kind=%s amount=%s category=%s source=%s",
            tx.id, chat_record.id, tx.kind, tx.amount, cat.name, source,
        )

    await state.clear()
    if not saved:
        if callback.message is not None:
            await callback.message.edit_text("Ничего не сохранено.", reply_markup=None)
        await callback.answer()
        return

    summary = "\n".join(
        f"{_KIND_LABELS[k]} · {name} · {amt:.2f} {chat_record.currency}"
        for k, amt, name in saved
    )
    if callback.message is not None:
        await callback.message.edit_text(
            f"✅ Записано {len(saved)}:\n\n{summary}", reply_markup=None
        )
    await callback.answer("Записано")


@router.callback_query(ConfirmExtracted.waiting, F.data == "txc:retry")
async def on_confirm_retry(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    if callback.message is not None:
        try:
            await callback.message.edit_text(
                "Попробуй переформулировать или используй /add вручную.",
                reply_markup=None,
            )
        except Exception:
            pass
    await callback.answer()


@router.callback_query(ConfirmExtracted.waiting, F.data == "txc:no")
async def on_confirm_no(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    if callback.message is not None:
        try:
            await callback.message.edit_text("Отменено.", reply_markup=None)
        except Exception:
            pass
    await callback.answer("Отменено")


async def _run_intake_pipeline(
    message: Message,
    text: str,
    state: FSMContext,
    conn: sqlite3.Connection,
    chat_record: Chat,
    extractor: IntentExtractor,
    source: TransactionSource,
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

    await state.set_state(ConfirmExtracted.waiting)
    await state.set_data({
        "raw_text": text,
        "transactions": [t.model_dump(mode="json") for t in valid],
        "source": source,
    })

    warning: str | None = None
    expense_total = sum(t.amount for t in valid if t.kind == "expense")
    if expense_total > 0:
        check = check_today_spend(
            conn, chat_record.id, chat_record.timezone, chat_record.pay_day,
            new_amount=expense_total,
        )
        if check.over:
            warning = _render_warning(check, chat_record.currency)

    preview = _render_preview(valid, chat_record.currency, result.confidence, warning)
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Подтвердить", callback_data="txc:ok"),
        InlineKeyboardButton(text="🔄 Неверно", callback_data="txc:retry"),
        InlineKeyboardButton(text="❌ Отмена", callback_data="txc:no"),
    ]])
    await message.reply(preview, reply_markup=kb)


def _render_preview(
    items: list[ParsedTransaction],
    currency: str,
    confidence: float,
    warning: str | None = None,
) -> str:
    lines = ["Распознал, подтверди:\n"]
    total = 0.0
    for t in items:
        marker = " [новая категория]" if t.is_new_category else ""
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


def _render_warning(check: SpendCheck, currency: str) -> str:
    return (
        f"⚠ Сегодня уже потрачено {check.today_spent:.2f} {currency}. "
        f"После операции будет {check.today_after:.2f}, "
        f"таргет {check.target_day:.2f}. Превышение: +{check.by:.2f}."
    )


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
