import type { Env } from './env.ts';

export default {
  async fetch(_req: Request, _env: Env): Promise<Response> {
    return new Response('not found', { status: 404 });
  },
  async scheduled(_controller: ScheduledController, _env: Env, _ctx: ExecutionContext): Promise<void> {},
} satisfies ExportedHandler<Env>;
