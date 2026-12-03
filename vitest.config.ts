import { defineConfig } from 'vitest/config';
import { cloudflareTest, readD1Migrations } from '@cloudflare/vitest-plugin';

export default defineConfig({
  plugins: [
    cloudflareTest(async () => ({
      wrangler: { configPath: './wrangler.jsonc' },
      miniflare: {
        bindings: {
          TEST_MIGRATIONS: await readD1Migrations('./migrations'),
          TELEGRAM_BOT_TOKEN: '123456:test-token',
          TELEGRAM_ADMIN_ID: '1000',
          GROQ_API_KEY: 'test-groq-key',
          GOOGLE_AI_STUDIO_API_KEY: 'test-gemini-key',
          TG_WEBHOOK_SECRET: 'test-webhook-secret',
          // a local .dev.vars turns the IP check off; tests keep it on
          CHECK_TELEGRAM_IP: 'on',
        },
      },
    })),
  ],
  test: { setupFiles: ['./test/apply-migrations.ts'] },
});
