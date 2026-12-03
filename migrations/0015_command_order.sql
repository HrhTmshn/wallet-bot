CREATE TABLE command_order (
  chat_id  INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
  command  TEXT    NOT NULL,
  position INTEGER NOT NULL,
  PRIMARY KEY (chat_id, command)
);
