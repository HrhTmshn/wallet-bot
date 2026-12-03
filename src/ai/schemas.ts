// What the AI returns, checked the way the old pydantic models checked it.
import { strip, parseFloatPy } from '../core/text.ts';
import { PyFloat, pyDumps } from '../core/pyjson.ts';
import { parsePydanticDatetime, pydanticIso } from '../core/pytime.ts';
import type { TxKind } from '../domain/models.ts';

const KINDS: readonly string[] = ['income', 'expense', 'saving', 'withdrawal'];

// Field names stay snake_case: this is the JSON the models produce and the
// shape stored in pending_extractions.
export interface ParsedTx {
  kind: TxKind;
  amount: number;
  category_name: string;
  is_new_category: boolean;
  is_lump_sum: boolean;
  occurred_at: number | null; // epoch microseconds, UTC
  note: string | null;
}

export interface Intent {
  transactions: ParsedTx[];
  clarification_needed: string | null;
  confidence: number;
}

export interface SearchFilter {
  note_keywords: string[];
  amount_min: number | null;
  amount_max: number | null;
  date_start: number | null; // epoch microseconds
  date_end: number | null;
  category_name: string | null;
  kind: TxKind | null;
  clarification_needed: string | null;
}

export interface CategoryHint {
  name: string;
  kind: TxKind;
}

export interface ChatContext {
  nowUs: number;
  timezone: string;
  currency: string;
  categories: CategoryHint[];
  learnedMappings: [string, string][];
  notes: [string, string][];
}

export class ValidationError extends Error {
  constructor(readonly errors: string[]) {
    super(`${errors.length} validation error(s): ${errors.join('; ')}`);
  }
}

type Obj = Record<string, unknown>;

class Checker {
  errors: string[] = [];

  fail(loc: string, msg: string, input: unknown): void {
    this.errors.push(`{'loc': (${loc}), 'msg': '${msg}', 'input': ${JSON.stringify(input)}}`);
  }

  float(o: Obj, key: string, loc: string, required: boolean): number | null | undefined {
    if (!(key in o)) {
      if (required) this.fail(loc, 'Field required', o);
      return undefined;
    }
    const v = o[key];
    if (v === null) {
      if (required) this.fail(loc, 'Input should be a valid number', v);
      return null;
    }
    if (typeof v === 'number') return v;
    if (typeof v === 'boolean') return v ? 1 : 0;
    if (typeof v === 'string') {
      const n = parseFloatPy(strip(v));
      if (n !== null) return n;
      this.fail(loc, 'Input should be a valid number, unable to parse string as a number', v);
      return undefined;
    }
    this.fail(loc, 'Input should be a valid number', v);
    return undefined;
  }

  bool(o: Obj, key: string, loc: string): boolean {
    if (!(key in o)) return false;
    const v = o[key];
    if (typeof v === 'boolean') return v;
    if (typeof v === 'number' && (v === 0 || v === 1)) return v === 1;
    if (typeof v === 'string') {
      const s = v.toLowerCase();
      if (['1', 'on', 't', 'true', 'y', 'yes'].includes(s)) return true;
      if (['0', 'off', 'f', 'false', 'n', 'no'].includes(s)) return false;
    }
    this.fail(loc, 'Input should be a valid boolean', v);
    return false;
  }

  str(o: Obj, key: string, loc: string, required: boolean): string | null {
    if (!(key in o)) {
      if (required) this.fail(loc, 'Field required', o);
      return null;
    }
    const v = o[key];
    if (typeof v === 'string') return v;
    if (v === null && !required) return null;
    this.fail(loc, 'Input should be a valid string', v);
    return null;
  }

  kind(o: Obj, key: string, loc: string, required: boolean): TxKind | null {
    if (!(key in o)) {
      if (required) this.fail(loc, 'Field required', o);
      return null;
    }
    const v = o[key];
    if (v === null && !required) return null;
    if (typeof v === 'string' && KINDS.includes(v)) return v as TxKind;
    this.fail(loc, "Input should be 'income', 'expense', 'saving' or 'withdrawal'", v);
    return null;
  }

  datetime(o: Obj, key: string, loc: string, what: string): number | null {
    if (!(key in o) || o[key] === null) return null;
    const p = parsePydanticDatetime(o[key]);
    if (!p) {
      this.fail(loc, 'Input should be a valid datetime', o[key]);
      return null;
    }
    if (!p.aware) {
      this.fail(loc, `Value error, ${what} must be timezone-aware`, o[key]);
      return null;
    }
    return p.us;
  }
}

function isObj(v: unknown): v is Obj {
  return typeof v === 'object' && v !== null && !Array.isArray(v);
}

function parseJson(content: string): unknown {
  try {
    return JSON.parse(content);
  } catch (e) {
    throw new ValidationError([`{'type': 'json_invalid', 'msg': 'Invalid JSON: ${(e as Error).message}'}`]);
  }
}

function parsedTx(c: Checker, v: unknown, i: number): ParsedTx | null {
  const loc = (f: string) => `'transactions', ${i}, '${f}'`;
  if (!isObj(v)) {
    c.fail(`'transactions', ${i}`, 'Input should be a valid dictionary or instance of ParsedTransaction', v);
    return null;
  }
  const before = c.errors.length;
  const tx: ParsedTx = {
    kind: c.kind(v, 'kind', loc('kind'), true)!,
    amount: c.float(v, 'amount', loc('amount'), true)!,
    category_name: c.str(v, 'category_name', loc('category_name'), true)!,
    is_new_category: c.bool(v, 'is_new_category', loc('is_new_category')),
    is_lump_sum: c.bool(v, 'is_lump_sum', loc('is_lump_sum')),
    occurred_at: c.datetime(v, 'occurred_at', loc('occurred_at'), 'occurred_at'),
    note: c.str(v, 'note', loc('note'), false),
  };
  return c.errors.length === before ? tx : null;
}

// ExtractedIntent.model_validate_json
export function parseIntent(content: string): Intent {
  const data = parseJson(content);
  const c = new Checker();
  if (!isObj(data)) throw new ValidationError([`{'msg': 'Input should be an object', 'input': ${JSON.stringify(data)}}`]);
  const transactions: ParsedTx[] = [];
  if ('transactions' in data) {
    const list = data.transactions;
    if (Array.isArray(list)) {
      list.forEach((v, i) => {
        const tx = parsedTx(c, v, i);
        if (tx) transactions.push(tx);
      });
    } else {
      c.fail("'transactions',", 'Input should be a valid list', list);
    }
  }
  const clarification = c.str(data, 'clarification_needed', "'clarification_needed',", false);
  const confidence = c.float(data, 'confidence', "'confidence',", true);
  if (c.errors.length) throw new ValidationError(c.errors);
  return { transactions, clarification_needed: clarification, confidence: confidence! };
}

// SearchFilter.model_validate_json
export function parseSearchFilter(content: string): SearchFilter {
  const data = parseJson(content);
  const c = new Checker();
  if (!isObj(data)) throw new ValidationError([`{'msg': 'Input should be an object', 'input': ${JSON.stringify(data)}}`]);
  const keywords: string[] = [];
  if ('note_keywords' in data) {
    const list = data.note_keywords;
    if (Array.isArray(list)) {
      list.forEach((v, i) => {
        if (typeof v === 'string') keywords.push(v);
        else c.fail(`'note_keywords', ${i}`, 'Input should be a valid string', v);
      });
    } else {
      c.fail("'note_keywords',", 'Input should be a valid list', list);
    }
  }
  const flt: SearchFilter = {
    note_keywords: keywords,
    amount_min: c.float(data, 'amount_min', "'amount_min',", false) ?? null,
    amount_max: c.float(data, 'amount_max', "'amount_max',", false) ?? null,
    date_start: c.datetime(data, 'date_start', "'date_start',", 'date'),
    date_end: c.datetime(data, 'date_end', "'date_end',", 'date'),
    category_name: c.str(data, 'category_name', "'category_name',", false),
    kind: c.kind(data, 'kind', "'kind',", false),
    clarification_needed: c.str(data, 'clarification_needed', "'clarification_needed',", false),
  };
  if (c.errors.length) throw new ValidationError(c.errors);
  return flt;
}

// The pending_extractions.transactions JSON: model_dump(mode="json") + json.dumps.
export function dumpTxs(txs: ParsedTx[]): string {
  return pyDumps(
    txs.map((t) => ({
      kind: t.kind,
      amount: new PyFloat(t.amount),
      category_name: t.category_name,
      is_new_category: t.is_new_category,
      is_lump_sum: t.is_lump_sum,
      occurred_at: t.occurred_at === null ? null : pydanticIso(t.occurred_at),
      note: t.note,
    })),
  );
}

// json.loads of what dumpTxs wrote (or the old bot wrote).
export function loadTxs(raw: string): ParsedTx[] {
  const list = JSON.parse(raw) as Obj[];
  return list.map((d) => {
    const at = d.occurred_at == null ? null : parsePydanticDatetime(d.occurred_at);
    return {
      kind: d.kind as TxKind,
      amount: Number(d.amount),
      category_name: String(d.category_name),
      is_new_category: Boolean(d.is_new_category),
      is_lump_sum: Boolean(d.is_lump_sum),
      occurred_at: at && at.aware ? at.us : null,
      note: (d.note as string | null) ?? null,
    };
  });
}
