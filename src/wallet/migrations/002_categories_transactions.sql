CREATE TABLE categories (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  chat_id     INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
  name        TEXT    NOT NULL,
  kind        TEXT    NOT NULL,
  is_archived INTEGER NOT NULL DEFAULT 0,
  created_at  TEXT    NOT NULL,
  UNIQUE(chat_id, name)
);

CREATE INDEX idx_categories_chat ON categories(chat_id, kind, is_archived);

CREATE TABLE transactions (
  id                  INTEGER PRIMARY KEY AUTOINCREMENT,
  chat_id             INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
  category_id         INTEGER NOT NULL REFERENCES categories(id),
  amount              REAL    NOT NULL,
  kind                TEXT    NOT NULL,
  occurred_at         TEXT    NOT NULL,
  source              TEXT    NOT NULL,
  raw_input           TEXT,
  ai_confidence       REAL,
  added_by_tg_user_id INTEGER REFERENCES telegram_users(telegram_user_id),
  created_at          TEXT    NOT NULL
);

CREATE INDEX idx_tx_chat_time ON transactions(chat_id, occurred_at);
