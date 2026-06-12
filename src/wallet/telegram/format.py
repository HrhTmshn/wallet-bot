import html

NBSP = " "  # неразрывный пробел


def hide_money(token: str, hide: bool) -> str:
    """Оборачивает уже отформатированный денежный токен в спойлер при hide=True.

    token — например "76.00 UAH", "+22000.00 UAH" или "76.00".
    """
    return f"<tg-spoiler>{token}</tg-spoiler>" if hide else token


def esc(text: str) -> str:
    """HTML-экранирование динамического текста (категории, заметки, транскрипт)."""
    return html.escape(text)


def fmt_money(value: float, currency: str) -> str:
    """Денежный токен с неразрывным пробелом между числом и валютой.

    Не даёт валюте «уехать» на новую строку отдельно от числа на узких экранах.
    """
    return f"{value:.2f}{NBSP}{currency}"


def money(value: float, currency: str, hide: bool) -> str:
    """fmt_money + опциональный спойлер. Основной хелпер для сумм с валютой."""
    return hide_money(fmt_money(value, currency), hide)
