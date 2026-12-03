// Dialog state per user in a chat, stored in D1 so it survives between requests.
import { toIso } from '../core/clock.ts';

export const States = {
  addKind: 'AddTransaction:waiting_kind',
  addCategory: 'AddTransaction:waiting_category',
  addAmount: 'AddTransaction:waiting_amount',
  addConfirm: 'AddTransaction:waiting_confirm',
  renameCategory: 'RenameCategory:waiting_name',
  autoreportTime: 'Settings:waiting_autoreport_time',
  payday: 'Settings:waiting_payday',
  maxplan: 'Settings:waiting_maxplan',
  commandNumber: 'CommandOrder:waiting_number',
} as const;

export type State = (typeof States)[keyof typeof States];
export type FsmData = Record<string, unknown>;

export class Fsm {
  private loaded = false;
  private state: string | null = null;
  private data: FsmData = {};

  constructor(
    private readonly db: D1Database,
    private readonly chatId: number,
    private readonly userId: number,
    private readonly now: number,
  ) {}

  private async load(): Promise<void> {
    if (this.loaded) return;
    const row = await this.db
      .prepare('SELECT state, data FROM fsm_state WHERE chat_id = ? AND user_id = ?')
      .bind(this.chatId, this.userId)
      .first<{ state: string | null; data: string }>();
    this.state = row?.state ?? null;
    this.data = row ? (JSON.parse(row.data) as FsmData) : {};
    this.loaded = true;
  }

  private async save(): Promise<void> {
    if (this.state === null && Object.keys(this.data).length === 0) {
      await this.db.prepare('DELETE FROM fsm_state WHERE chat_id = ? AND user_id = ?').bind(this.chatId, this.userId).run();
      return;
    }
    await this.db
      .prepare(
        `INSERT INTO fsm_state (chat_id, user_id, state, data, updated_at) VALUES (?, ?, ?, ?, ?)
         ON CONFLICT(chat_id, user_id) DO UPDATE SET state = excluded.state, data = excluded.data, updated_at = excluded.updated_at`,
      )
      .bind(this.chatId, this.userId, this.state, JSON.stringify(this.data), toIso(this.now))
      .run();
  }

  async getState(): Promise<string | null> {
    await this.load();
    return this.state;
  }

  async setState(state: State): Promise<void> {
    await this.load();
    this.state = state;
    await this.save();
  }

  async getData(): Promise<FsmData> {
    await this.load();
    return { ...this.data };
  }

  async updateData(patch: FsmData): Promise<void> {
    await this.load();
    this.data = { ...this.data, ...patch };
    await this.save();
  }

  async clear(): Promise<void> {
    this.loaded = true;
    this.state = null;
    this.data = {};
    await this.save();
  }
}
