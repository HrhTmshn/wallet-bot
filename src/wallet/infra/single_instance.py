from __future__ import annotations

import ctypes
from ctypes import wintypes

_ERROR_ALREADY_EXISTS = 183
_lock_handle: int | None = None

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CreateMutexW.restype = wintypes.HANDLE
_kernel32.GetLastError.restype = wintypes.DWORD
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL


def acquire(name: str) -> bool:
    """Try to claim a Windows named mutex. Returns True if this is the first
    process holding it, False if another instance is already running. The
    handle is kept module-level so the OS keeps the mutex alive for the
    lifetime of the Python process."""
    global _lock_handle
    handle = _kernel32.CreateMutexW(None, True, name)
    if not handle:
        return False
    if _kernel32.GetLastError() == _ERROR_ALREADY_EXISTS:
        _kernel32.CloseHandle(handle)
        return False
    _lock_handle = handle
    return True


