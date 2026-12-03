// /find: prompts waiting for a reply, and saved search results (for paging).
import { toIso } from '../core/clock.ts';
import { PyFloat, pyDumps, type PyValue } from '../core/pyjson.ts';
import { parsePyIsoformat, pyIsoformat } from '../core/pytime.ts';
import type { TxKind } from '../domain/models.ts';

// Dates in microseconds, as the AI gave them (the header shows them, the query cuts to seconds).
export interface SearchFilter {
  noteKeywords: string[];
  amountMin: number | null;
  amountMax: number | null;
  dateStart: number | null;
  dateEnd: number | null;
  categoryName: string | null;
  kind: TxKind | null;
}

export interface SearchSession {
  chatId: number;
  sid: string;
  filter: SearchFilter;
  header: string;
  createdAt: string;
}

export function isEmpty(f: SearchFilter): boolean {
  return (
    !f.noteKeywords.length &&
    [f.amountMin, f.amountMax, f.dateStart, f.dateEnd, f.categoryName, f.kind].every((v) => v === null)
  );
}

const num = (v: number | null): PyValue => (v === null ? null : new PyFloat(v));

function filterToJson(f: SearchFilter): string {
  return pyDumps({
    note_keywords: f.noteKeywords,
    amount_min: num(f.amountMin),
    amount_max: num(f.amountMax),
    date_start: f.dateStart === null ? null : pyIsoformat(f.dateStart),
    date_end: f.dateEnd === null ? null : pyIsoformat(f.dateEnd),
    category_name: f.categoryName,
    kind: f.kind,
  });
}

function filterFromJson(raw: string): SearchFilter {
  const d = JSON.parse(raw) as Record<string, unknown>;
  const date = (v: unknown) => (v ? parsePyIsoformat(String(v)) : null);
  return {
    noteKeywords: (d.note_keywords as string[] | null) || [],
    amountMin: (d.amount_min as number | null) ?? null,
    amountMax: (d.amount_max as number | null) ?? null,
    dateStart: date(d.date_start),
    dateEnd: date(d.date_end),
    categoryName: (d.category_name as string | null) ?? null,
    kind: (d.kind as TxKind | null) ?? null,
  };
}

export async function createSession(db: D1Database, chatId: number, sid: string, f: SearchFilter, header: string, now: number): Promise<void> {
  await db
    .prepare('INSERT OR REPLACE INTO search_sessions (chat_id, sid, filter_json, header, created_at) VALUES (?, ?, ?, ?, ?)')
    .bind(chatId, sid, filterToJson(f), header, toIso(now))
    .run();
}

export async function getSession(db: D1Database, chatId: number, sid: string): Promise<SearchSession | null> {
  const r = await db
    .prepare('SELECT * FROM search_sessions WHERE chat_id = ? AND sid = ?')
    .bind(chatId, sid)
    .first<{ chat_id: number; sid: string; filter_json: string; header: string; created_at: string }>();
  if (!r) return null;
  return { chatId: r.chat_id, sid: r.sid, filter: filterFromJson(r.filter_json), header: r.header, createdAt: r.created_at };
}

export async function createPending(db: D1Database, chatId: number, promptMsgId: number, now: number): Promise<void> {
  await db
    .prepare('INSERT OR REPLACE INTO pending_searches (chat_id, prompt_msg_id, created_at) VALUES (?, ?, ?)')
    .bind(chatId, promptMsgId, toIso(now))
    .run();
}

export async function findPending(db: D1Database, chatId: number, promptMsgId: number): Promise<boolean> {
  const r = await db
    .prepare('SELECT 1 AS one FROM pending_searches WHERE chat_id = ? AND prompt_msg_id = ?')
    .bind(chatId, promptMsgId)
    .first();
  return r !== null;
}

export async function deletePending(db: D1Database, chatId: number, promptMsgId: number): Promise<void> {
  await db.prepare('DELETE FROM pending_searches WHERE chat_id = ? AND prompt_msg_id = ?').bind(chatId, promptMsgId).run();
}
