CREATE TABLE chats (
  id                  INTEGER PRIMARY KEY AUTOINCREMENT,
  telegram_chat_id    INTEGER NOT NULL UNIQUE,
  kind                TEXT    NOT NULL,
  title               TEXT,
  status              TEXT    NOT NULL DEFAULT 'pending',
  currency            TEXT    NOT NULL DEFAULT 'UAH',
  timezone            TEXT    NOT NULL DEFAULT 'Europe/Kyiv',
  created_at          TEXT    NOT NULL,
  approved_at         TEXT
);

CREATE INDEX idx_chats_status ON chats(status);

CREATE TABLE telegram_users (
  telegram_user_id    INTEGER PRIMARY KEY,
  username            TEXT,
  first_name          TEXT,
  last_name           TEXT,
  first_seen_at       TEXT    NOT NULL
);
