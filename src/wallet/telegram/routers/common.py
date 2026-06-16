from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import Message

from wallet.infra.log import get_logger

logger = get_logger("router.common")

router = Router(name="common")


START_TEXT = (
    "Привет! Я Wallet — бот для семейного бюджета.\n\n"
    "Что я умею:\n"
    "• Понимаю свободный текст: «купил молоко 76», «зарплата 22000», «отложить 5000».\n"
    "• Понимаю голос — надиктуй покупки, я распознаю и предложу что записать.\n"
    "• Считаю бюджет по циклу (день / неделя / месяц).\n"
    "• Предупреждаю если на сегодня уже перетратил дневной таргет.\n\n"
    "Главные команды:\n"
    "/balance — где я по бюджету\n"
    "/day /week /month — отчёты за период\n"
    "/transactions — последние транзакции с возможностью править/удалить\n"
    "/add — добавить транзакцию пошагово (если не хочется писать текстом)\n"
    "/setpayday — установить день зарплаты для бюджетного цикла\n"
    "/help — полный список команд и пояснения"
)


HELP_TEXT = (
    "📖 <b>Команды Wallet</b>\n\n"
    "<b>— Ввод —</b>\n"
    "Просто напиши или надиктуй: «купил хлеб 40», «зарплата 25к», "
    "«отложить 7000 на накопления», «купил картошку 50 и хлеб 30» (можно "
    "несколько операций в одном сообщении). Я предложу что записать, ты "
    "подтверждаешь кнопкой ✅.\n\n"
    "/add — пошаговый ввод вручную (kind → category → amount → confirm).\n"
    "/cancel — отменить активный диалог.\n\n"
    "<b>— Просмотр и правки —</b>\n"
    "/transactions — последние транзакции списком (по 10 на страницу). "
    "Тап по строке открывает карточку, где можно сменить дату, сумму, "
    "категорию, описание, тип или удалить. Для суммы / описания / даты / "
    "новой категории — бот просит ответить (reply) на его сообщение.\n"
    "/find — найти транзакции словами. Бот попросит ответить (reply) на его "
    "сообщение — напиши или надиктуй что искать («расходы на сигареты за месяц», "
    "«всё дешевле 50», «долг другу»). Покажет совпадения в том же списке, что "
    "и /transactions — дальше открываешь карточку и правишь/удаляешь сам.\n\n"
    "<b>— Отчёты —</b>\n"
    "/balance — текущий бюджетный цикл: доступно, потрачено, остаток на день.\n"
    "/day — расходы за сегодня по категориям.\n"
    "/week — за текущую неделю (Пн → Пн).\n"
    "/month — полная картина за цикл: доход / расход / накопления, "
    "плюс бюджетный блок.\n"
    "/savings — баланс копилки отдельно: сколько накоплено всего и "
    "сколько отложено / возвращено в этом цикле.\n"
    "/chart — графики за период: состав расходов (разовые/ежедневные) и "
    "дневной план vs факт, плюс короткий AI-разбор «куда ушло и где сэкономить». "
    "<code>/chart day|week|month</code>; за прошлый период — числом назад: "
    "<code>/chart month 1</code> (прошлый цикл), <code>/chart day 29</code> "
    "(день 29 дней назад).\n\n"
    "<b>— Настройки чата —</b>\n"
    "/setpayday <code>N</code> — день получения зарплаты (1–31). "
    "Бюджетный цикл считается от него до него же в следующем месяце, "
    "а не от 1-го числа. <code>/setpayday off</code> — вернуть к "
    "календарному месяцу. <code>/setpayday</code> без числа — показать текущее.\n"
    "/maxplan <code>N</code> — потолок дневного плана. Если расчётный «на день» "
    "выше N, показываю N (излишек копится к концу цикла). "
    "<code>/maxplan off</code> — снять. <code>/maxplan</code> без числа — показать текущее.\n"
    "/hide <code>on</code>/<code>off</code> — прятать суммы под спойлер (как в моно/приват24, "
    "удобно в людных местах). Тап по сумме — показать. В списке /transactions суммы на кнопках "
    "маскируются как •••.\n"
    "/silent <code>on</code>/<code>off</code> — тихий режим: ответы бота приходят без звука "
    "(удобно в групповом чате).\n"
    "/hidesavings <code>on</code>/<code>off</code> — скрыть накопления из /balance и /month, "
    "чтобы большая копилка не расхолаживала. Из кошелька они всё равно вычитаются. "
    "Посмотреть копилку отдельно — /savings.\n"
    "/charttheme <code>light</code>/<code>dark</code> — тема графиков /chart (по умолчанию светлая).\n"
    "/autoreport — авто-отправка отчётов по расписанию (по умолчанию выключено). "
    "<code>/autoreport day|week|month ЧЧ:ММ</code> включить (например <code>/autoreport month 21:00</code> — "
    "в день зарплаты в 21:00 за прошлый цикл). <code>/autoreport week off</code> — выключить один, "
    "<code>/autoreport off</code> — все. Пустой период не присылается.\n\n"
    "<b>— Разовые vs ежедневные —</b>\n"
    "Бот сам помечает крупные нерегулярные траты (одежда, гаджеты, "
    "ремонт, путешествия) как «разовые». Они не считаются как «дневной "
    "перерасход», а размазываются по оставшимся дням цикла. "
    "Тип можно переключить кнопкой 🔁 в превью."
)


@router.message(Command("start"))
async def cmd_start(message: Message) -> None:
    await message.answer(START_TEXT)
    user_id = message.from_user.id if message.from_user else None
    logger.info("/start chat_id=%s user_id=%s", message.chat.id, user_id)


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    await message.answer(HELP_TEXT, parse_mode="HTML")
    user_id = message.from_user.id if message.from_user else None
    logger.info("/help chat_id=%s user_id=%s", message.chat.id, user_id)


@router.message(F.text & F.text.startswith("/"))
async def unknown_command(message: Message) -> None:
    await message.answer("Не знаю такую команду. /help — список команд.")
    logger.info(
        "unknown command chat_id=%s text=%r",
        message.chat.id, (message.text or "")[:80],
    )
