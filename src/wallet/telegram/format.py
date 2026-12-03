import html

NBSP = " "  # non-breaking space


def hide_money(token: str, hide: bool) -> str:
    """Wrap an already formatted money token in a spoiler when hide=True.

    token is e.g. "76.00 UAH", "+22000.00 UAH" or "76.00".
    """
    return f"<tg-spoiler>{token}</tg-spoiler>" if hide else token


def esc(text: str) -> str:
    """HTML-escape dynamic text (categories, notes, transcript)."""
    return html.escape(text)


def fmt_money(value: float, currency: str) -> str:
    """Money token with a non-breaking space between the number and the currency.

    Keeps the currency from wrapping onto a new line on its own on narrow screens.
    """
    return f"{value:.2f}{NBSP}{currency}"


def money(value: float, currency: str, hide: bool) -> str:
    """fmt_money plus an optional spoiler. The main helper for amounts with currency."""
    return hide_money(fmt_money(value, currency), hide)
