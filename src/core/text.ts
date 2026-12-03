// String parsing with the same edge cases as the original bot (str.strip,
// str.split, float(), int()).

const PY_SPACE = '\\t\\n\\v\\f\\r\\x1c-\\x20\\x85\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000';
const STRIP_RE = new RegExp(`^[${PY_SPACE}]+|[${PY_SPACE}]+$`, 'g');
const SPLIT1_RE = new RegExp(`^([^${PY_SPACE}]+)(?:[${PY_SPACE}]+([\\s\\S]*))?$`);

export function strip(s: string): string {
  return s.replace(STRIP_RE, '');
}

export function stripEnd(s: string, chars: string): string {
  let end = s.length;
  while (end > 0 && chars.includes(s[end - 1]!)) end--;
  return s.slice(0, end);
}

// s.split(maxsplit=1): first word and the rest (leading whitespace removed).
export function splitFirst(s: string): [string, string | null] | null {
  const lead = s.replace(new RegExp(`^[${PY_SPACE}]+`), '');
  if (!lead) return null;
  const m = SPLIT1_RE.exec(lead);
  if (!m) return null;
  return [m[1]!, m[2] ? m[2] : null];
}

// s.split() without arguments.
export function splitWords(s: string): string[] {
  const t = strip(s);
  return t ? t.split(new RegExp(`[${PY_SPACE}]+`)) : [];
}

const DIGITS = '[0-9](?:_?[0-9])*';
const FLOAT_RE = new RegExp(
  `^[+-]?(?:(?:${DIGITS})?\\.${DIGITS}|${DIGITS}\\.?)(?:[eE][+-]?${DIGITS})?$`,
);
const INT_RE = new RegExp(`^[+-]?${DIGITS}$`);

// float(s); null where Python raises ValueError.
export function parseFloatPy(s: string): number | null {
  const t = strip(s);
  const lower = t.toLowerCase();
  const sign = lower.startsWith('-') ? -1 : 1;
  const bare = lower.replace(/^[+-]/, '');
  if (bare === 'inf' || bare === 'infinity') return sign * Infinity;
  if (bare === 'nan') return NaN;
  if (!FLOAT_RE.test(t)) return null;
  return Number(t.replace(/_/g, ''));
}

// int(s); null where Python raises ValueError.
export function parseIntPy(s: string): number | null {
  const t = strip(s);
  if (!INT_RE.test(t)) return null;
  return Number(t.replace(/_/g, ''));
}

export function isDigits(s: string): boolean {
  return /^[0-9]+$/.test(s);
}
