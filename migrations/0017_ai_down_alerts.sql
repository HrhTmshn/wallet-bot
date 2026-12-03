-- Last day the admin was told an AI service is down (the Python bot kept it in memory).
CREATE TABLE ai_down_alerts (
  service TEXT PRIMARY KEY,
  sent_on TEXT NOT NULL
);
