from aiogram.types import BotCommand

# (name, description) in the default order of importance — the order shown
# in the slash suggestions. Toggle commands (/hide, /silent, /hidesavings,
# /charttheme, /autoreport) are deliberately left out — they live under /settings.
USER_COMMANDS: list[tuple[str, str]] = [
    ("balance", "Где я по бюджету"),
    ("add", "Добавить транзакцию вручную"),
    ("transactions", "Транзакции: правка и удаление"),
    ("find", "Найти транзакции словами"),
    ("day", "Расходы за сегодня"),
    ("week", "Отчёт за неделю"),
    ("month", "Отчёт за цикл (месяц)"),
    ("savings", "Баланс копилки"),
    ("chart", "Графики и AI-разбор"),
    ("categories", "Переименовать или удалить категории"),
    ("settings", "Все настройки чата"),
    ("commands", "Порядок команд в меню"),
    ("setpayday", "День зарплаты для цикла"),
    ("maxplan", "Потолок дневного плана"),
    ("help", "Список команд и пояснения"),
    ("cancel", "Отменить активный диалог"),
]

# Extra commands for the admin's menu (via BotCommandScopeChat).
ADMIN_COMMANDS: list[tuple[str, str]] = [
    ("chats", "Список всех чатов со статусами"),
    ("block", "Заблокировать чат: /block <id>"),
    ("unblock", "Снять блокировку: /unblock <id>"),
    ("forget", "Стереть чат из БД: /forget <id>"),
]


DESCRIPTIONS: dict[str, str] = {**dict(USER_COMMANDS), **dict(ADMIN_COMMANDS)}
DEFAULT_USER_ORDER: list[str] = [name for name, _ in USER_COMMANDS]
_ADMIN_TAIL: list[str] = [name for name, _ in ADMIN_COMMANDS]


def _to_bot_commands(pairs: list[tuple[str, str]]) -> list[BotCommand]:
    return [BotCommand(command=name, description=desc) for name, desc in pairs]


# The reorderable command set depends on the chat: the admin chat also owns the
# admin commands (intermixable with the user ones), everyone else only the user
# commands. is_admin threads through every reorder/render call so the listed set
# and the published slash menu always agree.
def default_order(is_admin: bool) -> list[str]:
    return DEFAULT_USER_ORDER + _ADMIN_TAIL if is_admin else list(DEFAULT_USER_ORDER)


def normalize(order: list[str], is_admin: bool) -> list[str]:
    canonical = default_order(is_admin)
    allowed = set(canonical)
    seen, result = set(), []
    for name in order:
        if name in allowed and name not in seen:
            result.append(name)
            seen.add(name)
    for name in canonical:
        if name not in seen:
            result.append(name)
    return result


def menu_for(order: list[str], *, is_admin: bool) -> list[BotCommand]:
    names = normalize(order, is_admin)
    return [BotCommand(command=n, description=DESCRIPTIONS[n]) for n in names]


def user_menu() -> list[BotCommand]:
    return menu_for([], is_admin=False)


def admin_menu() -> list[BotCommand]:
    return menu_for([], is_admin=True)


def move_up(order: list[str], name: str, is_admin: bool) -> list[str]:
    order = normalize(order, is_admin)
    i = order.index(name)
    if i > 0:
        order[i - 1], order[i] = order[i], order[i - 1]
    return order


def move_down(order: list[str], name: str, is_admin: bool) -> list[str]:
    order = normalize(order, is_admin)
    i = order.index(name)
    if i < len(order) - 1:
        order[i + 1], order[i] = order[i], order[i + 1]
    return order


def set_rank(order: list[str], name: str, rank: int, is_admin: bool) -> list[str]:
    # rank is 1-based and clamped into [1, N]; any out-of-range int lands at an edge
    order = normalize(order, is_admin)
    order.remove(name)
    target = max(1, min(rank, len(order) + 1))
    order.insert(target - 1, name)
    return order
