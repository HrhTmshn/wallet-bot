// Datetimes as the AI layer of the old bot handled them: pydantic parsing and
// serialisation, microsecond precision. Values are epoch microseconds (UTC).
import { pad2 } from './num.ts';

const MICRO = 1_000_000;

function parts(us: number): [string, string] {
  const sec = Math.floor(us / MICRO);
  const frac = us - sec * MICRO;
  const d = new Date(sec * 1000);
  const date =
    `${String(d.getUTCFullYear()).padStart(4, '0')}-${pad2(d.getUTCMonth() + 1)}-${pad2(d.getUTCDate())}` +
    `T${pad2(d.getUTCHours())}:${pad2(d.getUTCMinutes())}:${pad2(d.getUTCSeconds())}`;
  return [date, frac ? '.' + String(frac).padStart(6, '0') : ''];
}

// pydantic model_dump(mode="json") of a UTC datetime: "...Z".
export function pydanticIso(us: number): string {
  const [date, frac] = parts(us);
  return `${date}${frac}Z`;
}

// datetime.isoformat() of a UTC datetime: "...+00:00".
export function pyIsoformat(us: number): string {
  const [date, frac] = parts(us);
  return `${date}${frac}+00:00`;
}

export const usToMs = (us: number): number => Math.floor(us / 1000);
export const msToUs = (ms: number): number => ms * 1000;

const DT = /^(\d{4})-(\d{2})-(\d{2})(?:[Tt _](\d{2}):(\d{2})(?::(\d{2})(?:[.,](\d+))?)?)?\s*(?:([Zz])|([+-])(\d{2}):?(\d{2})?)?$/;

export type ParsedDatetime = { us: number; aware: true } | { aware: false };

// pydantic (lax) datetime input: ISO 8601 text or a unix timestamp
// (seconds, or milliseconds when large). null when it cannot be parsed.
export function parsePydanticDatetime(v: unknown): ParsedDatetime | null {
  if (typeof v === 'number' || (typeof v === 'string' && /^\s*-?\d+(\.\d+)?\s*$/.test(v))) {
    const n = Number(v);
    if (!Number.isFinite(n)) return null;
    const seconds = Math.abs(n) > 2e10 ? n / 1000 : n;
    return { us: Math.round(seconds * MICRO), aware: true };
  }
  if (typeof v !== 'string') return null;
  const m = DT.exec(v.trim());
  if (!m) return null;
  const [y, mo, d] = [Number(m[1]), Number(m[2]), Number(m[3])];
  const [h, mi, s] = [Number(m[4] ?? 0), Number(m[5] ?? 0), Number(m[6] ?? 0)];
  if (mo < 1 || mo > 12 || d < 1 || d > new Date(Date.UTC(y, mo, 0)).getUTCDate() || h > 23 || mi > 59 || s > 59) return null;
  const frac = m[7] ? Number(m[7].slice(0, 6).padEnd(6, '0')) : 0;
  if (!m[8] && !m[9]) return { aware: false };
  let offsetMin = 0;
  if (m[9]) {
    const oh = Number(m[10]);
    const om = Number(m[11] ?? 0);
    if (oh > 23 || om > 59) return null;
    offsetMin = (m[9] === '-' ? -1 : 1) * (oh * 60 + om);
  }
  const wall = Date.UTC(y, mo - 1, d, h, mi, s);
  return { us: (wall - offsetMin * 60_000) * 1000 + frac, aware: true };
}

// datetime.fromisoformat() of what pyIsoformat() wrote.
export function parsePyIsoformat(s: string): number {
  const p = parsePydanticDatetime(s);
  if (!p || !p.aware) throw new RangeError(`bad datetime ${s}`);
  return p.us;
}
