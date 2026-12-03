-- Dialog state of a user in a chat (the Python bot kept it in memory).
CREATE TABLE fsm_state (
  chat_id    INTEGER NOT NULL,
  user_id    INTEGER NOT NULL,
  state      TEXT,
  data       TEXT    NOT NULL DEFAULT '{}',
  updated_at TEXT    NOT NULL,
  PRIMARY KEY (chat_id, user_id)
);
