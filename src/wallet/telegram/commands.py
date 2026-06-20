from aiogram.types import BotCommand

# (имя, описание) в дефолтном порядке важности — так команды показываются
# в подсказке по слешу. Тоггл-команды (/hide, /silent, /hidesavings,
# /charttheme, /autoreport) намеренно не в меню — они под /settings.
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
    ("setpayday", "День зарплаты для цикла"),
    ("maxplan", "Потолок дневного плана"),
    ("help", "Список команд и пояснения"),
    ("cancel", "Отменить активный диалог"),
]

# Дополнительные команды для меню админа (через BotCommandScopeChat).
ADMIN_COMMANDS: list[tuple[str, str]] = [
    ("chats", "Список всех чатов со статусами"),
    ("block", "Заблокировать чат: /block <id>"),
    ("unblock", "Снять блокировку: /unblock <id>"),
    ("forget", "Стереть чат из БД: /forget <id>"),
]


def _to_bot_commands(pairs: list[tuple[str, str]]) -> list[BotCommand]:
    return [BotCommand(command=name, description=desc) for name, desc in pairs]


def user_menu() -> list[BotCommand]:
    return _to_bot_commands(USER_COMMANDS)


def admin_menu() -> list[BotCommand]:
    return _to_bot_commands(USER_COMMANDS + ADMIN_COMMANDS)
