from aiogram.fsm.state import State, StatesGroup


class AddTransaction(StatesGroup):
    waiting_kind = State()
    waiting_category = State()
    waiting_amount = State()
    waiting_confirm = State()


class RenameCategory(StatesGroup):
    waiting_name = State()


class Settings(StatesGroup):
    waiting_autoreport_time = State()
    waiting_payday = State()
    waiting_maxplan = State()


class CommandOrder(StatesGroup):
    waiting_number = State()
