-- Charts are drawn inside the Worker's CPU limit. If a drawing gets the Worker
-- killed, started_at stays set; the next report sees that and sends text instead
-- until text_until.
CREATE TABLE chart_guard (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  started_at INTEGER,
  text_until INTEGER
);
