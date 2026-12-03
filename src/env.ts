export interface Env {
  DB: D1Database;
  TELEGRAM_BOT_TOKEN: string;
  TELEGRAM_ADMIN_ID: string;
  GROQ_API_KEY: string;
  GOOGLE_AI_STUDIO_API_KEY: string;
  TG_WEBHOOK_SECRET: string;
  TZ: string;
  CURRENCY: string;
  // 'off' only for local runs, where updates come from the dev poller.
  CHECK_TELEGRAM_IP?: string;
}
