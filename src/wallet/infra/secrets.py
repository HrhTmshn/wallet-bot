from __future__ import annotations

import ctypes
from ctypes import wintypes


class SecretsError(RuntimeError):
    pass


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_byte)),
    ]


_crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

_crypt32.CryptProtectData.argtypes = [
    ctypes.POINTER(_DataBlob),
    wintypes.LPCWSTR,
    ctypes.POINTER(_DataBlob),
    ctypes.c_void_p,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(_DataBlob),
]
_crypt32.CryptProtectData.restype = wintypes.BOOL

_crypt32.CryptUnprotectData.argtypes = [
    ctypes.POINTER(_DataBlob),
    ctypes.POINTER(wintypes.LPWSTR),
    ctypes.POINTER(_DataBlob),
    ctypes.c_void_p,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(_DataBlob),
]
_crypt32.CryptUnprotectData.restype = wintypes.BOOL

_kernel32.LocalFree.argtypes = [ctypes.c_void_p]
_kernel32.LocalFree.restype = ctypes.c_void_p


def _make_blob(data: bytes) -> _DataBlob:
    buf = (ctypes.c_byte * len(data)).from_buffer_copy(data)
    return _DataBlob(cbData=len(data), pbData=ctypes.cast(buf, ctypes.POINTER(ctypes.c_byte))), buf


def encrypt(plaintext: bytes, description: str = "wallet-env") -> bytes:
    blob_in, _keepalive = _make_blob(plaintext)
    blob_out = _DataBlob()
    ok = _crypt32.CryptProtectData(
        ctypes.byref(blob_in),
        description,
        None, None, None, 0,
        ctypes.byref(blob_out),
    )
    if not ok:
        raise SecretsError(
            f"CryptProtectData failed, GetLastError={ctypes.get_last_error()}"
        )
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        _kernel32.LocalFree(blob_out.pbData)


def decrypt(ciphertext: bytes) -> bytes:
    blob_in, _keepalive = _make_blob(ciphertext)
    blob_out = _DataBlob()
    descr = wintypes.LPWSTR()
    ok = _crypt32.CryptUnprotectData(
        ctypes.byref(blob_in),
        ctypes.byref(descr),
        None, None, None, 0,
        ctypes.byref(blob_out),
    )
    if not ok:
        raise SecretsError(
            f"CryptUnprotectData failed, GetLastError={ctypes.get_last_error()}. "
            "Likely encrypted under a different Windows user — re-run --encrypt-env "
            "on this machine and account."
        )
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        _kernel32.LocalFree(blob_out.pbData)
        if descr:
            _kernel32.LocalFree(descr)


def parse_env_text(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if (value.startswith('"') and value.endswith('"')) or (
            value.startswith("'") and value.endswith("'")
        ):
            value = value[1:-1]
        if key:
            result[key] = value
    return result
