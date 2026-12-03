ALTER TABLE chats ADD COLUMN chart_theme TEXT NOT NULL DEFAULT 'light';

CREATE TABLE report_schedule (
  chat_id INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
  period  TEXT    NOT NULL,
  hour    INTEGER NOT NULL,
  minute  INTEGER NOT NULL DEFAULT 0,
  enabled INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY (chat_id, period)
);

CREATE TABLE report_sent_state (
  chat_id      INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
  period       TEXT    NOT NULL,
  last_sent_at TEXT    NOT NULL,
  PRIMARY KEY (chat_id, period)
);
