import html


def hide_money(token: str, hide: bool) -> str:
    """Оборачивает уже отформатированный денежный токен в спойлер при hide=True.

    token — например "76.00 UAH", "+22000.00 UAH" или "76.00".
    """
    return f"<tg-spoiler>{token}</tg-spoiler>" if hide else token


def esc(text: str) -> str:
    """HTML-экранирование динамического текста (категории, заметки, транскрипт)."""
    return html.escape(text)
