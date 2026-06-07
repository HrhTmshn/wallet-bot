"""Encrypt the project's .env into .env.dpapi using Windows DPAPI.

Equivalent to `wallet.exe --encrypt-env`, but for the developer machine where
Python is installed. Run it once per env-update cycle.

Usage (from project root, with venv active):
    python tools/encrypt_env.py            # encrypts ./.env -> ./.env.dpapi
    python tools/encrypt_env.py path/to/.env
"""
from __future__ import annotations

import sys
from pathlib import Path

# Make `wallet.*` imports work without an editable install
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from wallet.infra.secrets import encrypt  # noqa: E402


def main(argv: list[str]) -> int:
    src = Path(argv[1]) if len(argv) > 1 else Path(".env")
    src = src.resolve()
    if not src.exists():
        print(f"error: {src} not found", file=sys.stderr)
        return 1
    out = src.parent / (src.name + ".dpapi")
    plaintext = src.read_bytes()
    out.write_bytes(encrypt(plaintext))
    print(f"wrote {out} ({len(out.read_bytes())} bytes)")
    print(f"now delete plaintext {src} on prod machines")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
