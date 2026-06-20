import re

from wallet.telegram import commands

_NAME_RE = re.compile(r"^[a-z0-9_]{1,32}$")


def test_user_command_names_valid():
    for name, desc in commands.USER_COMMANDS:
        assert _NAME_RE.match(name), name
        assert 1 <= len(desc) <= 256, name


def test_admin_command_names_valid():
    for name, desc in commands.ADMIN_COMMANDS:
        assert _NAME_RE.match(name), name
        assert 1 <= len(desc) <= 256, name


def test_no_duplicate_names_in_combined_menu():
    names = [n for n, _ in commands.USER_COMMANDS + commands.ADMIN_COMMANDS]
    assert len(names) == len(set(names))


def test_toggle_commands_not_in_menu():
    names = {n for n, _ in commands.USER_COMMANDS}
    assert names.isdisjoint({"hide", "silent", "hidesavings", "charttheme", "autoreport"})


def test_balance_is_first():
    assert commands.USER_COMMANDS[0][0] == "balance"


def test_admin_menu_is_user_plus_admin_in_order():
    user = commands.user_menu()
    full = commands.admin_menu()
    assert len(full) == len(commands.USER_COMMANDS) + len(commands.ADMIN_COMMANDS)
    # пользовательские идут первыми и в том же порядке
    assert [c.command for c in full[: len(user)]] == [c.command for c in user]
    assert [c.command for c in full[len(user):]] == [n for n, _ in commands.ADMIN_COMMANDS]


def test_user_menu_returns_bot_commands():
    menu = commands.user_menu()
    assert menu[0].command == "balance"
    assert menu[0].description == "Где я по бюджету"
