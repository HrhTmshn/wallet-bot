CREATE TABLE pending_extractions (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  chat_id         INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
  preview_msg_id  INTEGER,
  raw_text        TEXT    NOT NULL,
  transactions    TEXT    NOT NULL,
  source          TEXT    NOT NULL,
  confidence      REAL    NOT NULL DEFAULT 1.0,
  created_at      TEXT    NOT NULL
);

CREATE INDEX idx_pending_chat ON pending_extractions(chat_id);
CREATE INDEX idx_pending_created_at ON pending_extractions(created_at);
