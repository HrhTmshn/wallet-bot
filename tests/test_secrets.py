import sys

import pytest

from wallet.infra.secrets import parse_env_text


def test_parse_env_text_basic():
    text = "FOO=bar\nBAZ=qux\n"
    assert parse_env_text(text) == {"FOO": "bar", "BAZ": "qux"}


def test_parse_env_text_strips_quotes():
    text = 'FOO="quoted"\nBAR=\'single\'\nBAZ=naked\n'
    assert parse_env_text(text) == {"FOO": "quoted", "BAR": "single", "BAZ": "naked"}


def test_parse_env_text_ignores_comments_and_blank():
    text = "# top comment\n\nFOO=bar\n# inline\nBAZ=qux\n   \n"
    assert parse_env_text(text) == {"FOO": "bar", "BAZ": "qux"}


def test_parse_env_text_keeps_equals_in_value():
    text = "URL=https://example.com/?a=1&b=2\n"
    assert parse_env_text(text) == {"URL": "https://example.com/?a=1&b=2"}


def test_parse_env_text_ignores_lines_without_equals():
    text = "FOO=bar\nnotanenvline\nBAZ=qux\n"
    assert parse_env_text(text) == {"FOO": "bar", "BAZ": "qux"}


def test_parse_env_text_strips_whitespace_around_keys_and_values():
    text = "  FOO  =  bar  \n"
    assert parse_env_text(text) == {"FOO": "bar"}


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows-only")
def test_dpapi_roundtrip_preserves_bytes():
    from wallet.infra.secrets import decrypt, encrypt
    data = b"TELEGRAM_BOT_TOKEN=abc:DEF\nTELEGRAM_ADMIN_ID=12345\n"
    ciphertext = encrypt(data)
    assert ciphertext != data
    assert len(ciphertext) > len(data)
    assert decrypt(ciphertext) == data


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows-only")
def test_dpapi_decrypt_garbage_raises():
    from wallet.infra.secrets import SecretsError, decrypt
    with pytest.raises(SecretsError):
        decrypt(b"\x00\x00\x00not a real dpapi blob")
