import sqlite3
from pathlib import Path

from wallet.infra.log import get_logger

logger = get_logger("storage")


def _pylower(s):
    # SQLite's built-in LOWER() folds ASCII only; this handles Cyrillic etc.
    return s.lower() if isinstance(s, str) else s


def register_functions(conn: sqlite3.Connection) -> None:
    conn.create_function("pylower", 1, _pylower, deterministic=True)


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    register_functions(conn)
    return conn


def migrations_dir() -> Path:
    # wallet/storage/db.py → wallet/migrations/
    return Path(__file__).resolve().parent.parent / "migrations"


def run_migrations(conn: sqlite3.Connection, mig_dir: Path | None = None) -> int:
    mig_dir = mig_dir or migrations_dir()
    conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY)")
    row = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
    current = row[0] if row and row[0] is not None else 0

    pending = sorted(
        p for p in mig_dir.glob("*.sql") if len(p.name) >= 3 and p.name[:3].isdigit()
    )
    applied = 0
    for f in pending:
        version = int(f.name[:3])
        if version <= current:
            continue
        sql = f.read_text(encoding="utf-8")
        logger.info("applying migration %s", f.name)
        with conn:
            conn.executescript(sql)
            conn.execute("INSERT INTO schema_version (version) VALUES (?)", (version,))
        applied += 1

    final = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] or 0
    logger.info("schema version: %s (applied %d new)", final, applied)
    return final
