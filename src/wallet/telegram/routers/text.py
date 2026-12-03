import json
import sqlite3
from datetime import datetime, timedelta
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
    ReceiptParser,
    SearchFilterExtractor,
    TranscriptionProvider,
)
from wallet.ai.schemas import CategoryHint, ChatContext, ParsedTransaction
from wallet.domain.budget import (
    ConservationCheck,
    check_conservation,
    check_today_spend,
)
from wallet.domain.models import Chat, PendingExtraction, TransactionSource
from wallet.infra.clock import now_utc
from wallet.infra.log import get_logger
from wallet.storage import category_repo, pending_repo, transaction_repo
from wallet.telegram.format import esc, hide_money
from wallet.telegram.routers.find import maybe_handle_find_reply
from wallet.telegram.routers.tx_edit import maybe_handle_tx_edit_reply

logger = get_logger("router.text")

router = Router(name="text")

_KIND_LABELS = {
    "income": "💰 Доход",
    "expense": "💸 Расход",
    "saving": "🐷 Накопление",
    "withdrawal": "💵 Возврат",
}

MAX_INPUT_CHARS = 500
MAX_VOICE_SECONDS = 120
MAX_NEW_CATEGORY_CHARS = 30
MAX_RECEIPT_BYTES = 5_000_000
MAX_RECEIPT_PDF_BYTES = 10_000_000


@router.message(StateFilter(None), F.text & ~F.text.startswith("/"))
async def on_free_text(
    message: Message,
    conn: sqlite3.Connection,
    chat_record: Chat,
    extractor: IntentExtractor,
    search_extractor: SearchFilterExtractor,
) -> None:
    text = (message.text or "").strip()
    if not text:
        return

    if await maybe_handle_tx_edit_reply(message, text, conn, chat_record):
        return

    if await _maybe_handle_category_reply(message, text, conn, chat_record):
        return

    if await maybe_handle_find_reply(message, text, conn, chat_record, search_extractor):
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
    search_extractor: SearchFilterExtractor,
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
        await message.reply("Сервис распознавания занят. Попробуй через минуту или напиши текстом.")
        return
    except (AIBadResponse, AIProviderError):
        logger.exception("whisper failed chat=%s", chat_record.id)
        await message.reply("Не получилось распознать голос. Попробуй текстом.")
        return

    if not transcript:
        await message.reply("Не расслышал. Попробуй ещё раз чётче или текстом.")
        return

    if await maybe_handle_tx_edit_reply(message, transcript, conn, chat_record):
        return

    if await _maybe_handle_category_reply(message, transcript, conn, chat_record):
        return

    if await maybe_handle_find_reply(message, transcript, conn, chat_record, search_extractor):
        return

    await _run_intake_pipeline(
        message, transcript, conn, chat_record, extractor,
        source="voice", intro=f"🎙 Распознал: «{esc(transcript)}»",
    )


@router.message(StateFilter(None), F.photo)
async def on_free_photo(
    message: Message,
    conn: sqlite3.Connection,
    chat_record: Chat,
    receipt_parser: ReceiptParser,
    bot: Bot,
) -> None:
    if not message.photo:
        return
    photo = message.photo[-1]
    if photo.file_size and photo.file_size > MAX_RECEIPT_BYTES:
        await message.reply(
            f"Фото слишком тяжёлое ({photo.file_size // 1024} KB, лимит "
            f"{MAX_RECEIPT_BYTES // 1024} KB). Сожми или переснимь."
        )
        return

    try:
        buf = BytesIO()
        await bot.download(photo, destination=buf)
        buf.seek(0)
        image = buf.read()
    except Exception:
        logger.exception("photo download failed chat=%s", chat_record.id)
        await message.reply("Не получилось скачать фото. Попробуй ещё раз.")
        return

    ctx = _build_chat_context(conn, chat_record)
    try:
        result = await receipt_parser.parse(image, "image/jpeg", ctx)
    except AIRateLimited:
        await message.reply("Сервис распознавания занят. Попробуй через минуту.")
        return
    except (AIBadResponse, AIProviderError):
        logger.exception("receipt parser failed chat=%s", chat_record.id)
        await message.reply(
            "Не получилось распознать чек. Переснимь при хорошем свете."
        )
        return

    await _process_extracted_intent(
        message, result, raw_text="[receipt photo]",
        conn=conn, chat_record=chat_record,
        source="receipt", intro="📸 Распознал чек:",
    )


@router.message(StateFilter(None), F.document.mime_type == "application/pdf")
async def on_free_pdf(
    message: Message,
    conn: sqlite3.Connection,
    chat_record: Chat,
    receipt_parser: ReceiptParser,
    bot: Bot,
) -> None:
    doc = message.document
    if doc is None or not doc.file_id:
        return
    if doc.file_size and doc.file_size > MAX_RECEIPT_PDF_BYTES:
        await message.reply(
            f"PDF слишком тяжёлый ({doc.file_size // 1024} KB, лимит "
            f"{MAX_RECEIPT_PDF_BYTES // 1024} KB)."
        )
        return

    try:
        buf = BytesIO()
        await bot.download(doc, destination=buf)
        buf.seek(0)
        pdf = buf.read()
    except Exception:
        logger.exception("pdf download failed chat=%s", chat_record.id)
        await message.reply("Не получилось скачать PDF. Попробуй ещё раз.")
        return

    ctx = _build_chat_context(conn, chat_record)
    try:
        result = await receipt_parser.parse(pdf, "application/pdf", ctx)
    except AIRateLimited:
        await message.reply("Сервис распознавания занят. Попробуй через минуту.")
        return
    except (AIBadResponse, AIProviderError):
        logger.exception("pdf receipt parser failed chat=%s", chat_record.id)
        await message.reply("Не получилось распознать PDF-чек.")
        return

    await _process_extracted_intent(
        message, result, raw_text="[receipt pdf]",
        conn=conn, chat_record=chat_record,
        source="receipt", intro="📄 Распознал PDF-чек:",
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

    await _render_preview(callback, pending, tx_dicts, conn, chat_record)
    await callback.answer("Тип переключён")


@router.callback_query(F.data.startswith("txc:cat:"))
async def on_show_picker(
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

    if pending.awaiting_new_cat_for_idx is not None:
        pending_repo.set_awaiting_new_cat(conn, pid, None)

    try:
        tx_dicts = json.loads(pending.transactions_json)
    except json.JSONDecodeError:
        await callback.answer("Ошибка данных", show_alert=True)
        return
    if not (0 <= idx < len(tx_dicts)):
        await callback.answer("out of range", show_alert=True)
        return

    try:
        item = ParsedTransaction.model_validate(tx_dicts[idx])
    except Exception:
        await callback.answer("Ошибка данных", show_alert=True)
        return

    cats = category_repo.list_for_chat(conn, chat_record.id, kind=item.kind)
    text = _render_picker_text(item, chat_record.hide_amounts)
    kb = _build_picker_keyboard(pid, idx, item, cats)
    if callback.message is not None:
        try:
            await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        except Exception:
            pass
    await callback.answer()


@router.callback_query(F.data.startswith("txc:catpick:"))
async def on_pick_existing(
    callback: CallbackQuery,
    conn: sqlite3.Connection,
    chat_record: Chat,
) -> None:
    try:
        _, _, pid_str, idx_str, cat_id_str = (callback.data or "").split(":", 4)
        pid = int(pid_str)
        idx = int(idx_str)
        cat_id = int(cat_id_str)
    except (ValueError, IndexError):
        await callback.answer("bad callback", show_alert=True)
        return

    pending = pending_repo.get_by_id(conn, pid)
    if pending is None or pending.chat_id != chat_record.id:
        await callback.answer("Уже обработано")
        return

    cat = category_repo.get_by_id(conn, cat_id)
    if cat is None or cat.chat_id != chat_record.id:
        await callback.answer("Категория не найдена", show_alert=True)
        return

    try:
        tx_dicts = json.loads(pending.transactions_json)
    except json.JSONDecodeError:
        await callback.answer("Ошибка данных", show_alert=True)
        return
    if not (0 <= idx < len(tx_dicts)):
        await callback.answer("out of range", show_alert=True)
        return

    tx_dicts[idx]["category_name"] = cat.name
    tx_dicts[idx]["is_new_category"] = False
    pending_repo.update_transactions(conn, pid, json.dumps(tx_dicts))
    pending_repo.set_awaiting_new_cat(conn, pid, None)

    await _render_preview(callback, pending, tx_dicts, conn, chat_record)
    await callback.answer("Категория обновлена")


@router.callback_query(F.data.startswith("txc:catnew:"))
async def on_start_new_category(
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
        await callback.answer("Ошибка данных", show_alert=True)
        return
    if not (0 <= idx < len(tx_dicts)):
        await callback.answer("out of range", show_alert=True)
        return

    try:
        item = ParsedTransaction.model_validate(tx_dicts[idx])
    except Exception:
        await callback.answer("Ошибка данных", show_alert=True)
        return

    pending_repo.set_awaiting_new_cat(conn, pid, idx)
    text = _render_newcat_text(item)
    kb = _build_newcat_keyboard(pid)
    if callback.message is not None:
        try:
            await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        except Exception:
            pass
    await callback.answer()


@router.callback_query(F.data.startswith("txc:catback:"))
async def on_picker_back(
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

    if pending.awaiting_new_cat_for_idx is not None:
        pending_repo.set_awaiting_new_cat(conn, pid, None)

    try:
        tx_dicts = json.loads(pending.transactions_json)
    except json.JSONDecodeError:
        await callback.answer("Ошибка данных", show_alert=True)
        return

    await _render_preview(callback, pending, tx_dicts, conn, chat_record)
    await callback.answer()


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

    items: list[ParsedTransaction] = []
    for raw_tx in tx_dicts:
        try:
            items.append(ParsedTransaction.model_validate(raw_tx))
        except Exception:
            logger.exception("invalid transaction dict in pending: %r", raw_tx)
            continue

    # The balance may have changed between showing the preview and the tap (another
    # pending in the same chat). Re-check before committing — never go below zero.
    check = check_conservation(
        conn, chat_record.id, chat_record.timezone, chat_record.pay_day,
        [(t.kind, t.amount) for t in items],
    )
    if not check.ok:
        if callback.message is not None:
            await callback.message.edit_text(
                _block_msg(check, chat_record.currency), reply_markup=None
            )
        await callback.answer("Недостаточно средств", show_alert=True)
        return

    added_by = callback.from_user.id if callback.from_user else None
    saved: list[tuple[str, float, str, bool, str | None]] = []
    for t in items:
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
            note=t.note,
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

    hide = chat_record.hide_amounts
    summary = "\n".join(
        f"{_KIND_LABELS[k]} · {esc(name)}{' [разовая]' if is_lump else ''} · "
        f"{hide_money(f'{amt:.2f} {chat_record.currency}', hide)}"
        f"{' — ' + esc(note) if note else ''}"
        for k, amt, name, is_lump, note in saved
    )
    if callback.message is not None:
        await callback.message.edit_text(
            f"✅ Записано {len(saved)}:\n\n{summary}", reply_markup=None,
            parse_mode="HTML",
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


async def _maybe_handle_category_reply(
    message: Message,
    text: str,
    conn: sqlite3.Connection,
    chat_record: Chat,
) -> bool:
    if message.reply_to_message is None:
        return False
    pending = pending_repo.find_by_preview_msg_id(
        conn, chat_record.id, message.reply_to_message.message_id
    )
    if pending is None or pending.awaiting_new_cat_for_idx is None:
        return False
    await _handle_new_category_name(message, pending, text, conn, chat_record)
    return True


async def _handle_new_category_name(
    message: Message,
    pending: PendingExtraction,
    name: str,
    conn: sqlite3.Connection,
    chat_record: Chat,
) -> None:
    idx = pending.awaiting_new_cat_for_idx
    if idx is None:
        return
    name = name.strip().rstrip(".,;!?")
    if not name or name.startswith("/"):
        await message.reply(
            "Имя категории не может быть пустым или начинаться с /. Попробуй ещё раз."
        )
        return
    if len(name) > MAX_NEW_CATEGORY_CHARS:
        await message.reply(
            f"Имя слишком длинное (макс {MAX_NEW_CATEGORY_CHARS} симв.). Сократи."
        )
        return

    try:
        tx_dicts = json.loads(pending.transactions_json)
    except json.JSONDecodeError:
        return
    if not (0 <= idx < len(tx_dicts)):
        return

    item_kind = tx_dicts[idx].get("kind")
    existing = next(
        (
            c for c in category_repo.list_for_chat(conn, chat_record.id, kind=item_kind)
            if c.name.lower() == name.lower()
        ),
        None,
    )
    if existing is not None:
        tx_dicts[idx]["category_name"] = existing.name
        tx_dicts[idx]["is_new_category"] = False
    else:
        tx_dicts[idx]["category_name"] = name
        tx_dicts[idx]["is_new_category"] = True

    pending_repo.update_transactions(conn, pending.id, json.dumps(tx_dicts))
    pending_repo.set_awaiting_new_cat(conn, pending.id, None)

    if pending.preview_msg_id is not None:
        text, kb = _build_preview_view(
            pending.id, tx_dicts, pending.confidence, conn, chat_record
        )
        try:
            await message.bot.edit_message_text(
                chat_id=message.chat.id,
                message_id=pending.preview_msg_id,
                text=text,
                reply_markup=kb,
            )
        except Exception:
            logger.exception("edit preview after newcat reply failed")


RECEIPT_MAX_AGE = timedelta(days=31)


def _drop_bad_receipt_date(t: ParsedTransaction, now: datetime) -> ParsedTransaction:
    # Some tills print a wrong clock (2018 on a fresh receipt). Such a date hides the
    # purchase from day/month reports, so fall back to "now" instead.
    if t.occurred_at is None:
        return t
    if now - RECEIPT_MAX_AGE <= t.occurred_at <= now + timedelta(days=1):
        return t
    logger.warning("receipt date %s out of range, using now", t.occurred_at.isoformat())
    return t.model_copy(update={"occurred_at": None})


def _match_category_kind(
    conn: sqlite3.Connection, chat_db_id: int, t: ParsedTransaction
) -> ParsedTransaction:
    existing = category_repo.get_by_name(conn, chat_db_id, t.category_name)
    if existing is None or existing.kind == t.kind:
        return t
    same_kind = category_repo.list_for_chat(conn, chat_db_id, kind=t.kind)
    if not same_kind:
        return t
    pick = next((c for c in same_kind if c.name == "Прочее"), same_kind[0])
    logger.warning(
        "category %r is %s, tx is %s: using %r",
        existing.name, existing.kind, t.kind, pick.name,
    )
    return t.model_copy(update={"category_name": pick.name, "is_new_category": False})


def _build_chat_context(
    conn: sqlite3.Connection, chat_record: Chat
) -> ChatContext:
    cats = category_repo.list_for_chat(conn, chat_record.id)
    learned = transaction_repo.top_note_category_mappings(conn, chat_record.id)
    return ChatContext(
        now_utc=now_utc(),
        timezone=chat_record.timezone,
        currency=chat_record.currency,
        categories=[CategoryHint(name=c.name, kind=c.kind) for c in cats],
        learned_mappings=learned,
    )


async def _run_intake_pipeline(
    message: Message,
    text: str,
    conn: sqlite3.Connection,
    chat_record: Chat,
    extractor: IntentExtractor,
    source: TransactionSource,
    intro: str | None = None,
) -> None:
    ctx = _build_chat_context(conn, chat_record)
    logger.debug(
        "intake source=%s chat=%s text=%r categories=%d learned=%d",
        source, chat_record.id, text, len(ctx.categories), len(ctx.learned_mappings),
    )
    try:
        result = await extractor.extract(text, ctx)
    except AIRateLimited:
        await message.reply("Сервис распознавания занят. Попробуй через минуту.")
        return
    except (AIBadResponse, AIProviderError):
        logger.exception("AI provider failed for chat=%s", chat_record.id)
        await message.reply("Не получилось разобрать. Попробуй переформулировать или /add.")
        return

    await _process_extracted_intent(
        message, result, raw_text=text,
        conn=conn, chat_record=chat_record,
        source=source, intro=intro,
    )


async def _process_extracted_intent(
    message: Message,
    result,
    *,
    raw_text: str,
    conn: sqlite3.Connection,
    chat_record: Chat,
    source: TransactionSource,
    intro: str | None = None,
) -> None:
    valid = [t for t in result.transactions if t.amount > 0]
    logger.debug(
        "extracted chat=%s n_tx=%d valid=%d confidence=%.2f kinds=%s clarify=%r",
        chat_record.id, len(result.transactions), len(valid), result.confidence,
        [t.kind for t in valid], result.clarification_needed,
    )
    if not valid:
        if result.clarification_needed:
            await message.reply(result.clarification_needed)
        return

    if source == "receipt":
        valid = [_drop_bad_receipt_date(t, now_utc()) for t in valid]
    valid = [_match_category_kind(conn, chat_record.id, t) for t in valid]

    tx_dicts = [t.model_dump(mode="json") for t in valid]
    pending = pending_repo.create(
        conn,
        chat_id=chat_record.id,
        raw_text=raw_text,
        transactions_json=json.dumps(tx_dicts),
        source=source,
        confidence=float(result.confidence),
    )

    body, kb = _build_preview_view(
        pending.id, tx_dicts, result.confidence, conn, chat_record
    )
    preview = body
    if intro:
        preview = f"{intro}\n\n{preview}"
    sent = await message.reply(preview, reply_markup=kb, parse_mode="HTML")
    pending_repo.set_preview_msg_id(conn, pending.id, sent.message_id)


async def _render_preview(
    callback: CallbackQuery,
    pending: PendingExtraction,
    tx_dicts: list[dict],
    conn: sqlite3.Connection,
    chat_record: Chat,
) -> None:
    text, kb = _build_preview_view(
        pending.id, tx_dicts, pending.confidence, conn, chat_record
    )
    if callback.message is not None:
        try:
            await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        except Exception:
            pass


# The record preview always shows amounts in the clear — the user checks that the
# bot parsed the receipt/voice/text correctly. The spoiler applies only after confirm.
_PREVIEW_HIDE = False


def _build_preview_view(
    pid: int,
    tx_dicts: list[dict],
    confidence: float,
    conn: sqlite3.Connection,
    chat: Chat,
) -> tuple[str, InlineKeyboardMarkup]:
    items = [ParsedTransaction.model_validate(d) for d in tx_dicts]
    warning = _compute_warning(items, conn, chat, _PREVIEW_HIDE)
    check = check_conservation(
        conn, chat.id, chat.timezone, chat.pay_day,
        [(t.kind, t.amount) for t in items],
    )
    block = None if check.ok else _block_msg(check, chat.currency, _PREVIEW_HIDE)
    text = _render_preview_text(
        items, chat.currency, confidence, warning, block, _PREVIEW_HIDE
    )
    kb = _build_confirm_keyboard(items, pid, allow_confirm=check.ok)
    return text, kb


def _block_msg(check: ConservationCheck, currency: str, hide: bool) -> str:
    if check.violated == "savings":
        amt = hide_money(f"{check.savings_base:.2f} {currency}", hide)
        return f"🚫 Не могу записать: в копилке только {amt}."
    amt = hide_money(f"{check.wallet_base:.2f} {currency}", hide)
    return f"🚫 Не могу записать: в кошельке только {amt}."


def _compute_warning(
    items: list[ParsedTransaction], conn: sqlite3.Connection, chat: Chat, hide: bool
) -> str | None:
    expense_daily = sum(
        t.amount for t in items if t.kind == "expense" and not t.is_lump_sum
    )
    if expense_daily <= 0:
        return None
    check = check_today_spend(
        conn, chat.id, chat.timezone, chat.pay_day, new_amount=expense_daily,
        max_daily_plan=chat.max_daily_plan,
    )
    if not check.over:
        return None
    spent = hide_money(f"{check.today_spent:.2f} {chat.currency}", hide)
    after = hide_money(f"{check.today_after:.2f}", hide)
    target = hide_money(f"{check.target_day:.2f}", hide)
    by = hide_money(f"{check.by:.2f}", hide)
    return (
        f"⚠ Сегодня уже потрачено {spent}. "
        f"После операции будет {after}, "
        f"таргет {target}. Превышение: +{by}."
    )


def _build_confirm_keyboard(
    items: list[ParsedTransaction], pid: int, *, allow_confirm: bool = True
) -> InlineKeyboardMarkup:
    if allow_confirm:
        rows = [[
            InlineKeyboardButton(text="✅ Подтвердить", callback_data=f"txc:ok:{pid}"),
            InlineKeyboardButton(text="❌ Отмена", callback_data=f"txc:no:{pid}"),
        ]]
    else:
        rows = [[
            InlineKeyboardButton(text="❌ Отмена", callback_data=f"txc:no:{pid}"),
        ]]
    for idx, t in enumerate(items):
        if t.kind == "expense":
            if t.is_lump_sum:
                lump_label = f"🔁 «{_short(t)}» → ежедневная"
            else:
                lump_label = f"🔁 «{_short(t)}» → разовая"
            rows.append([
                InlineKeyboardButton(text=lump_label, callback_data=f"txc:lump:{pid}:{idx}")
            ])
        if t.kind == "withdrawal":
            continue  # a savings withdrawal has a single category — no choice needed
        cat_label = f"📂 «{_short(t)}» → {t.category_name}"
        if len(cat_label) > 60:
            cat_label = cat_label[:58] + "…"
        rows.append([
            InlineKeyboardButton(text=cat_label, callback_data=f"txc:cat:{pid}:{idx}")
        ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _render_picker_text(item: ParsedTransaction, hide: bool = False) -> str:
    label = esc(item.note or item.category_name)
    amount = hide_money(f"{item.amount:.2f}", hide)
    return (
        f"Выбери категорию для «{label}» ({_KIND_LABELS[item.kind]} · "
        f"{amount}):"
    )


def _build_picker_keyboard(
    pid: int, idx: int, item: ParsedTransaction, cats
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for c in cats:
        marker = "✓ " if c.name == item.category_name and not item.is_new_category else ""
        row.append(
            InlineKeyboardButton(
                text=f"{marker}{c.name}",
                callback_data=f"txc:catpick:{pid}:{idx}:{c.id}",
            )
        )
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([
        InlineKeyboardButton(text="✏ Создать новую", callback_data=f"txc:catnew:{pid}:{idx}")
    ])
    rows.append([
        InlineKeyboardButton(text="← Назад", callback_data=f"txc:catback:{pid}")
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _render_newcat_text(item: ParsedTransaction) -> str:
    label = esc(item.note or item.category_name)
    return (
        f"Ответь на это сообщение названием новой категории для «{label}» "
        f"(до {MAX_NEW_CATEGORY_CHARS} симв.).\n\n"
        f"Или ← Назад чтобы вернуться к превью."
    )


def _build_newcat_keyboard(pid: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="← Назад", callback_data=f"txc:catback:{pid}")
    ]])


def _short(t: ParsedTransaction) -> str:
    text = t.note or t.category_name
    return text if len(text) <= 20 else text[:18] + "…"


def _render_preview_text(
    items: list[ParsedTransaction],
    currency: str,
    confidence: float,
    warning: str | None = None,
    block: str | None = None,
    hide: bool = False,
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
        note = f" — {esc(t.note)}" if t.note else ""
        amount = hide_money(f"{t.amount:.2f} {currency}", hide)
        lines.append(
            f"{_KIND_LABELS[t.kind]} · {esc(t.category_name)}{marker} · "
            f"{amount}{note}"
        )
        total += t.amount
    if len(items) > 1:
        lines.append(f"\nИтого: {hide_money(f'{total:.2f} {currency}', hide)}")
    if confidence < 0.7:
        lines.append(f"\n⚠ Уверенность: {int(confidence * 100)}%")
    if warning:
        lines.append("")
        lines.append(warning)
    if block:
        lines.append("")
        lines.append(block)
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
