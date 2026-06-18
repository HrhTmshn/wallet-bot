"""PIL-рендер графиков отчёта: состав расходов (разовые/ежедневные) и дневной
план vs факт с метками доход/копилка. Рендер в память (bytes), без файлов на диск.
Движок — Pillow (уже в бандле, exe не растёт). Только Windows-окружение."""
from __future__ import annotations

import datetime as dt
import io
from collections import defaultdict
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont

from wallet.domain import budget as budget_mod
from wallet.infra import clock
from wallet.storage import transaction_repo

_FONT_REGULAR = ["C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/arial.ttf"]
_FONT_BOLD = ["C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arialbd.ttf"]

THEMES = {
    "light": dict(bg=(255, 255, 255), ink=(33, 33, 33), grid=(228, 228, 228), muted=(140, 140, 140)),
    "dark": dict(bg=(24, 26, 27), ink=(235, 235, 235), grid=(55, 58, 60), muted=(150, 150, 150)),
}
DAILY_C = (66, 133, 244)
LUMP_C = (245, 158, 35)
GREEN, RED, GREY = (38, 174, 96), (235, 80, 70), (170, 170, 170)
INCOME_C, SAVE_C, WITHDRAW_C = (66, 133, 244), (142, 68, 173), (26, 160, 160)
_TOL = 0.15  # допуск «по плану» для нейтрального цвета
_LEGEND = [("↑ доход", INCOME_C), ("↓ в копилку", SAVE_C), ("↑ из копилки", WITHDRAW_C)]


def _draw_legend(d: ImageDraw.ImageDraw, x: float, y: float) -> None:
    f = _font(12, True)
    for label, color in _LEGEND:
        d.text((x, y), label, font=f, fill=color)
        x += d.textlength(label, font=f) + 18


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    for path in (_FONT_BOLD if bold else _FONT_REGULAR):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _money(v: float) -> str:
    return f"{v:,.0f}".replace(",", " ")


def _png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def period_bounds(chat, period: str, back: int = 0) -> tuple[dt.datetime, dt.datetime, str]:
    """Границы периода в UTC + локальная подпись. back = на сколько периодов назад."""
    tz_name = chat.timezone
    tz = ZoneInfo(tz_name)
    utc = dt.timezone.utc
    now_local = dt.datetime.now(tz)
    back = max(0, back)

    if period == "day":
        day = (now_local - dt.timedelta(days=back)).date()
        start_local = dt.datetime(day.year, day.month, day.day, tzinfo=tz)
        end_local = start_local + dt.timedelta(days=1)
        start, end = start_local.astimezone(utc), end_local.astimezone(utc)
    elif period == "week":
        monday = (now_local - dt.timedelta(days=now_local.weekday())).date()
        s = monday - dt.timedelta(days=7 * back)
        start_local = dt.datetime(s.year, s.month, s.day, tzinfo=tz)
        end_local = start_local + dt.timedelta(days=7)
        start, end = start_local.astimezone(utc), end_local.astimezone(utc)
    elif chat.pay_day is None:  # календарный месяц со сдвигом
        idx = now_local.year * 12 + (now_local.month - 1) - back
        y, m = divmod(idx, 12)
        m += 1
        start_local = dt.datetime(y, m, 1, tzinfo=tz)
        ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
        end_local = dt.datetime(ny, nm, 1, tzinfo=tz)
        start, end = start_local.astimezone(utc), end_local.astimezone(utc)
    else:  # зарплатный цикл со сдвигом назад через ref
        start, end = clock.cycle_bounds_utc(tz_name, chat.pay_day)
        for _ in range(back):
            ref = start - dt.timedelta(days=1)
            start, end = clock.cycle_bounds_utc(tz_name, chat.pay_day, ref=ref)

    sl = clock.to_local(start, tz_name).date()
    el = (clock.to_local(end, tz_name) - dt.timedelta(seconds=1)).date()
    label = sl.strftime("%d.%m") if period == "day" else f"{sl.strftime('%d.%m')} – {el.strftime('%d.%m')}"
    return start, end, label


# ---------- состав расходов (двухцветный бар) ----------

def render_breakdown(rows: list[tuple[str, float, float]], currency: str, title: str, theme: str) -> bytes:
    """rows: [(category, daily_sum, lump_sum), ...] по убыванию суммы."""
    t = THEMES.get(theme, THEMES["light"])
    n = len(rows)
    W, H = 920, 120 + 56 * n + 20
    img = Image.new("RGB", (W, H), t["bg"])
    d = ImageDraw.Draw(img)
    d.text((40, 26), title, font=_font(26, True), fill=t["ink"])
    d.rounded_rectangle([40, 74, 60, 90], 4, fill=DAILY_C)
    d.text((66, 72), "ежедневные", font=_font(14), fill=t["ink"])
    d.rounded_rectangle([200, 74, 220, 90], 4, fill=LUMP_C)
    d.text((226, 72), "разовые", font=_font(14), fill=t["ink"])

    totals = [dl + lp for _, dl, lp in rows]
    total = sum(totals) or 1.0
    mx = max(totals) or 1.0
    x0 = 40 + 200
    bar_max = W - x0 - 190
    y = 112
    for name, dl, lp in rows:
        tot = dl + lp
        d.text((40, y + 9), name[:20], font=_font(18), fill=t["ink"])
        wtot = int(bar_max * tot / mx)
        wd = int(wtot * dl / tot) if tot else 0
        if wd > 0:
            d.rectangle([x0, y, x0 + wd, y + 36], fill=DAILY_C)
        if wtot - wd > 0:
            d.rectangle([x0 + wd, y, x0 + wtot, y + 36], fill=LUMP_C)
        d.text((x0 + wtot + 12, y + 8), f"{_money(tot)} {currency}  ·  {100 * tot / total:.0f}%",
               font=_font(17, True), fill=t["ink"])
        y += 56
    return _png(img)


# ---------- дневной план vs факт + события ----------

def _gather_plan_series(conn, chat, start_utc: dt.datetime, end_utc: dt.datetime):
    tz = chat.timezone
    sl = clock.to_local(start_utc, tz).date()
    el = clock.to_local(end_utc - dt.timedelta(seconds=1), tz).date()
    total_days = max(1, (el - sl).days + 1)
    days = [sl + dt.timedelta(days=i) for i in range(total_days)]
    today = clock.to_local(clock.now_utc(), tz).date()

    exp = defaultdict(float)
    inc = defaultdict(float)
    sav = defaultdict(float)  # нетто saving−withdrawal за день
    for tx in transaction_repo.list_in_period(conn, chat.id, start_utc, end_utc):
        day = clock.to_local(tx.occurred_at, tz).date()
        if tx.kind == "expense" and not tx.is_lump_sum:
            exp[day] += tx.amount
        elif tx.kind == "income":
            inc[day] += tx.amount
        elif tx.kind == "saving":
            sav[day] += tx.amount
        elif tx.kind == "withdrawal":
            sav[day] -= tx.amount

    cycle_end_local = clock.to_local(end_utc, tz).date()
    plan, actual = [], []
    ti = -1
    for i, day in enumerate(days):
        if day > today:
            continue
        ti = i
        eod = clock.to_local(start_utc, tz).replace(
            year=day.year, month=day.month, day=day.day, hour=23, minute=59, second=59
        ).astimezone(dt.timezone.utc)
        wb = transaction_repo.wallet_balance_asof(conn, chat.id, eod)
        days_left = max(1, (cycle_end_local - day).days)
        p = max(0.0, wb) / days_left
        if chat.max_daily_plan is not None:
            p = min(p, chat.max_daily_plan)
        plan.append(p)
        actual.append(exp.get(day, 0.0))

    events = {}  # date -> list[(text, color)]
    for day in days[: ti + 1]:
        ev = []
        if inc.get(day):
            ev.append((f"↑ +{_money(inc[day])}", INCOME_C))
        if sav.get(day):
            s = sav[day]
            ev.append((f"↓ −{_money(s)}", SAVE_C) if s > 0 else (f"↑ +{_money(-s)}", WITHDRAW_C))
        if ev:
            events[day] = ev
    return days, plan, actual, ti, events


def render_plan(conn, chat, start_utc: dt.datetime, end_utc: dt.datetime, title: str, theme: str) -> bytes | None:
    days, plan, actual, ti, events = _gather_plan_series(conn, chat, start_utc, end_utc)
    if ti < 1:  # меньше двух прошедших дней — тренда нет
        return None
    t = THEMES.get(theme, THEMES["light"])
    W, H = 960, 560
    img = Image.new("RGB", (W, H), t["bg"])
    d = ImageDraw.Draw(img)
    d.text((40, 22), title, font=_font(26, True), fill=t["ink"])
    d.text((40, 56), "линия — план/день,  столбик — факт (красн>плана, серый≈, зелён<)",
           font=_font(13), fill=t["muted"])
    L, R, T, Bm = 90, W - 40, 100, H - 120
    m = ti + 1
    ymax = max(max(plan), max(actual), 1.0) * 1.15
    py = lambda v: Bm - (Bm - T) * v / ymax
    for g in range(6):
        v = ymax * g / 5
        yy = py(v)
        d.line([L, yy, R, yy], fill=t["grid"], width=1)
        d.text((10, yy - 8), _money(v), font=_font(13), fill=t["muted"])
    bw = (R - L) / m
    show_inline_events = m <= 10
    axf = _font(13)
    use_ddmm = bw >= d.textlength("00.00", font=axf) + 4  # иначе только число (месяц в шапке)
    for i in range(m):
        day = days[i]
        x = L + bw * i + bw * 0.25
        p, a = plan[i], actual[i]
        col = GREY if (p > 0 and abs(a - p) <= _TOL * p) else (RED if a > p else GREEN)
        d.rectangle([x, py(a), x + bw * 0.5, Bm], fill=col)
        cx = L + bw * i + bw * 0.5
        label = day.strftime("%d.%m") if use_ddmm else day.strftime("%d")
        lw = d.textlength(label, font=axf)
        d.text((cx - lw / 2, Bm + 8), label, font=axf, fill=t["ink"])
        if show_inline_events and day in events:
            line = Bm + 30
            for txt, color in events[day]:
                d.text((cx - 42, line), txt, font=_font(12, True), fill=color)
                line += 18
    pp = [(L + bw * i + bw * 0.5, py(plan[i])) for i in range(m)]
    if len(pp) > 1:
        d.line(pp, fill=INCOME_C, width=3, joint="curve")
    for x, y in pp:
        d.ellipse([x - 4, y - 4, x + 4, y + 4], fill=INCOME_C)
    if show_inline_events:
        _draw_legend(d, L, H - 24)
    else:
        _draw_legend(d, L, H - 46)
        items = list(events.items())[:6]
        if items:
            ef = _font(12, True)
            x, y = L, H - 24
            d.text((x, y), "события: ", font=_font(12), fill=t["muted"])
            x += d.textlength("события: ", font=_font(12))
            for k, (day, ev) in enumerate(items):
                if k:
                    sep = "  ·  "
                    d.text((x, y), sep, font=_font(12), fill=t["muted"])
                    x += d.textlength(sep, font=_font(12))
                pre = day.strftime("%d.%m") + " "
                d.text((x, y), pre, font=_font(12), fill=t["muted"])
                x += d.textlength(pre, font=_font(12))
                for txt, color in ev:
                    seg = txt + " "
                    d.text((x, y), seg, font=ef, fill=color)
                    x += d.textlength(seg, font=ef)
    return _png(img)


# ---------- точная ASCII-разбивка по категориям (в коде, не AI) ----------

def ascii_breakdown(rows: list[tuple[str, float, float]], currency: str, width: int = 10) -> str:
    total = sum(dl + lp for _, dl, lp in rows) or 1.0
    lines = []
    for name, dl, lp in rows:
        tot = dl + lp
        pct = 100 * tot / total
        filled = round(width * tot / total)
        bar = "█" * filled + "·" * (width - filled)
        lines.append(f"{name}: {bar} {pct:.0f}% ({_money(tot)} {currency})")
    return "\n".join(lines)
