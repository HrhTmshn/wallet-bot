import sqlite3
import uuid

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from wallet.ai.interfaces import (
    AIBadResponse,
    AIProviderError,
    AIRateLimited,
    SearchFilterExtractor,
)
from wallet.ai.schemas import CategoryHint, ChatContext, SearchFilter
from wallet.domain.models import Chat, TransactionFilter
from wallet.infra.clock import now_utc, to_local
from wallet.infra.log import get_logger
from wallet.storage import category_repo, search_repo, transaction_repo
from wallet.telegram.format import esc, hide_money
from wallet.telegram.routers.tx_edit import render_search_card, render_search_list

logger = get_logger("router.find")

router = Router(name="find")

FIND_PROMPT = (
    "🔎 Сообщи, что искать — ответь (reply) на это сообщение текстом или голосом.\n"
    "Например: «расходы на сигареты за месяц», «всё дешевле 50», «долг другу»."
)

_KIND_LABEL = {
    "income": "доходы",
    "expense": "расходы",
    "saving": "накопления",
    "withdrawal": "возвраты",
}


@router.message(Command("find"))
async def cmd_find(
    message: Message, conn: sqlite3.Connection, chat_record: Chat
) -> None:
    sent = await message.answer(FIND_PROMPT)
    search_repo.create_pending(conn, chat_id=chat_record.id, prompt_msg_id=sent.message_id)
    logger.info("/find prompt chat=%s msg=%s", chat_record.id, sent.message_id)


async def maybe_handle_find_reply(
    message: Message,
    text: str,
    conn: sqlite3.Connection,
    chat: Chat,
    search_extractor: SearchFilterExtractor,
) -> bool:
    if message.reply_to_message is None:
        return False
    prompt_msg_id = message.reply_to_message.message_id
    if not search_repo.find_pending(conn, chat.id, prompt_msg_id):
        return False

    ctx = _build_search_context(conn, chat)
    logger.debug("find query chat=%s text=%r", chat.id, text)
    try:
        flt_ai = await search_extractor.extract_filter(text, ctx)
    except AIRateLimited:
        # infrastructure failure: leave the prompt alone, pending stays alive — can reply again
        await message.reply("Сервис поиска занят. Ответь на то же сообщение ещё раз через минуту.")
        return True
    except (AIBadResponse, AIProviderError):
        logger.exception("search extractor failed chat=%s", chat.id)
        await message.reply("Не получилось разобрать запрос. Ответь ещё раз или вызови /find заново.")
        return True

    # query interpreted — drop the pending and mutate the prompt message itself
    search_repo.delete_pending(conn, chat.id, prompt_msg_id)

    if flt_ai.clarification_needed:
        await _show(message, f"🤔 {esc(flt_ai.clarification_needed)}\n\nВызови /find и попробуй точнее.")
        return True

    flt = _to_transaction_filter(flt_ai)
    if flt.is_empty():
        await _show(message, "Не понял, что искать. Вызови /find и уточни запрос, или открой /transactions.")
        return True

    header = _build_header(chat, flt)
    total = transaction_repo.count_by_filters(conn, chat.id, flt)
    logger.debug("find result chat=%s total=%d filter=%s", chat.id, total, flt)
    if total == 0:
        await _show(message, f"{header}\n\nНичего не нашёл. Вызови /find и уточни, или открой /transactions.")
        return True

    sid = uuid.uuid4().hex[:10]
    search_repo.create_session(conn, chat_id=chat.id, sid=sid, flt=flt, header=header)

    if total == 1:
        tx = transaction_repo.list_by_filters(conn, chat.id, flt, limit=1, offset=0)[0]
        body, kb = render_search_card(conn, chat, tx, sid)
        body = f"{header}\n\n{body}"
    else:
        body, kb = render_search_list(conn, chat, sid, page=0)
    await _show(message, body, kb)
    return True


async def _show(message: Message, text: str, kb=None) -> None:
    """Mutate the prompt message (reply target) into the search result.

    So the user doesn't think they can reply to it again. Falls back to a new
    message if the edit fails (message too old/deleted).
    """
    target = message.reply_to_message
    if target is not None:
        try:
            await target.edit_text(text, reply_markup=kb, parse_mode="HTML")
            return
        except Exception:
            logger.exception("find: edit prompt failed, sending new message")
    await message.answer(text, reply_markup=kb, parse_mode="HTML")


def _build_search_context(conn: sqlite3.Connection, chat: Chat) -> ChatContext:
    cats = category_repo.list_nonempty_for_chat(conn, chat.id)
    return ChatContext(
        now_utc=now_utc(),
        timezone=chat.timezone,
        currency=chat.currency,
        categories=[CategoryHint(name=c.name, kind=c.kind) for c in cats],
        notes=transaction_repo.distinct_notes(conn, chat.id, limit=40),
    )


def _to_transaction_filter(f: SearchFilter) -> TransactionFilter:
    return TransactionFilter(
        note_keywords=list(f.note_keywords),
        amount_min=f.amount_min,
        amount_max=f.amount_max,
        date_start=f.date_start,
        date_end=f.date_end,
        category_name=f.category_name,
        kind=f.kind,
    )


def _amt(value: float, chat: Chat) -> str:
    return f"{value:g} {chat.currency}"


def _build_header(chat: Chat, flt: TransactionFilter) -> str:
    parts: list[str] = []
    if flt.kind:
        parts.append(_KIND_LABEL.get(flt.kind, flt.kind))
    if flt.category_name:
        parts.append(f"категория «{esc(flt.category_name)}»")
    if flt.note_keywords:
        words = " / ".join(f"«{esc(k)}»" for k in flt.note_keywords)
        parts.append(f"по слову {words}" if len(flt.note_keywords) == 1 else f"по словам {words}")

    amount_part: str | None = None
    if flt.amount_min is not None and flt.amount_max is not None:
        if flt.amount_min == flt.amount_max:
            amount_part = f"ровно {_amt(flt.amount_min, chat)}"
        else:
            amount_part = f"{_amt(flt.amount_min, chat)} – {_amt(flt.amount_max, chat)}"
    elif flt.amount_min is not None:
        amount_part = f"от {_amt(flt.amount_min, chat)}"
    elif flt.amount_max is not None:
        amount_part = f"до {_amt(flt.amount_max, chat)}"
    if amount_part is not None:
        parts.append(hide_money(amount_part, chat.hide_amounts))

    date_part = _date_range_label(chat, flt)
    if date_part:
        parts.append(date_part)

    desc = " · ".join(parts) if parts else "все транзакции"
    return f"🔎 {desc}"


def _date_range_label(chat: Chat, flt: TransactionFilter) -> str | None:
    def fmt(dt) -> str:
        return to_local(dt, chat.timezone).strftime("%d.%m.%Y")

    if flt.date_start and flt.date_end:
        return f"{fmt(flt.date_start)} – {fmt(flt.date_end)}"
    if flt.date_start:
        return f"с {fmt(flt.date_start)}"
    if flt.date_end:
        return f"до {fmt(flt.date_end)}"
    return None
