CREATE TABLE pending_tx_edits (
  chat_id         INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
  prompt_msg_id   INTEGER NOT NULL,
  transaction_id  INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
  field           TEXT    NOT NULL CHECK(field IN ('amount','note','date','new_category')),
  card_msg_id     INTEGER NOT NULL,
  list_page       INTEGER NOT NULL,
  created_at      TEXT    NOT NULL,
  PRIMARY KEY (chat_id, prompt_msg_id)
);

CREATE INDEX idx_pending_tx_edits_created_at ON pending_tx_edits(created_at);
