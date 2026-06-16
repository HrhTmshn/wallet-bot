CREATE TABLE search_sessions (
  chat_id     INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
  sid         TEXT    NOT NULL,
  filter_json TEXT    NOT NULL,
  header      TEXT    NOT NULL,
  created_at  TEXT    NOT NULL,
  PRIMARY KEY (chat_id, sid)
);
CREATE INDEX idx_search_sessions_created_at ON search_sessions(created_at);

CREATE TABLE pending_searches (
  chat_id       INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
  prompt_msg_id INTEGER NOT NULL,
  created_at    TEXT    NOT NULL,
  PRIMARY KEY (chat_id, prompt_msg_id)
);
CREATE INDEX idx_pending_searches_created_at ON pending_searches(created_at);

ALTER TABLE pending_tx_edits ADD COLUMN list_sid TEXT;
