// Number helpers that keep the exact output of the original bot.

// Same as Python's f"{x:.2f}": round half to even on exact binary ties
// (x.125, x.375, ...), where Number.prototype.toFixed rounds up.
export function fixed2(x: number): string {
  if (Number.isNaN(x)) return 'nan';
  if (!Number.isFinite(x)) return x > 0 ? 'inf' : '-inf';
  if (Object.is(x, -0)) return '-0.00';
  const scaled = x * 100;
  if (Number.isInteger(x * 8) && !Number.isInteger(x * 4)) {
    const lower = Math.floor(scaled);
    const even = lower % 2 === 0 ? lower : lower + 1;
    const s = (Math.abs(even) / 100).toFixed(2);
    return even < 0 || (even === 0 && x < 0) ? `-${s}` : s;
  }
  return x.toFixed(2);
}

// Python round(x) to an integer: half to even.
export function pyRound(x: number): number {
  const f = Math.floor(x);
  const d = x - f;
  if (d > 0.5) return f + 1;
  if (d < 0.5) return f;
  return f % 2 === 0 ? f : f + 1;
}

// Python f"{x:.0f}".
export function fixed0(x: number): string {
  if (Number.isNaN(x)) return 'nan';
  if (!Number.isFinite(x)) return x > 0 ? 'inf' : '-inf';
  const n = pyRound(x);
  return n === 0 && (x < 0 || Object.is(x, -0)) ? '-0' : String(n);
}

// Python f"{x:,.0f}" with another thousands separator (charts use a no-break space).
export function groupedInt(x: number, sep = String.fromCharCode(0xa0)): string {
  const s = fixed0(x);
  const neg = s.startsWith('-');
  const digits = neg ? s.slice(1) : s;
  return (neg ? '-' : '') + digits.replace(/\B(?=(\d{3})+(?!\d))/g, sep);
}

// Python's sum() over floats (3.12+ uses Neumaier compensated summation).
export function pySum(values: Iterable<number>): number {
  let total = 0;
  let comp = 0;
  for (const x of values) {
    const t = total + x;
    if (Math.abs(total) >= Math.abs(x)) comp += total - t + x;
    else comp += x - t + total;
    total = t;
  }
  return comp !== 0 && Number.isFinite(comp) ? total + comp : total;
}

// "1.5e+16" style exponent from JS "1.5e16".
function pyExp(s: string, minDigits: number): string {
  const [mant, exp] = s.split('e') as [string, string];
  const sign = exp.startsWith('-') ? '-' : '+';
  return `${mant}e${sign}${exp.replace(/^[+-]/, '').padStart(minDigits, '0')}`;
}

// Python repr() of a finite float: shortest round-trip digits, ".0" on whole
// numbers, scientific notation below 1e-4 and from 1e16.
export function pyRepr(x: number): string {
  const a = Math.abs(x);
  if (a !== 0 && (a < 1e-4 || a >= 1e16)) return pyExp(x.toExponential(), 2);
  const s = String(x);
  return Number.isInteger(x) ? `${Object.is(x, -0) ? '-0' : s}.0` : s;
}

// Python f"{x:g}": 6 significant digits, trailing zeros dropped.
export function fmtG(x: number): string {
  if (Number.isNaN(x)) return 'nan';
  if (!Number.isFinite(x)) return x > 0 ? 'inf' : '-inf';
  if (x === 0) return Object.is(x, -0) ? '-0' : '0';
  const e = x.toExponential(5);
  const exp = Number(e.split('e')[1]);
  if (exp < -4 || exp >= 6) {
    const [mant, rest] = e.split('e') as [string, string];
    const m = mant.includes('.') ? mant.replace(/0+$/, '').replace(/\.$/, '') : mant;
    return pyExp(`${m}e${rest}`, 2);
  }
  const s = x.toFixed(Math.max(0, 5 - exp));
  return s.includes('.') ? s.replace(/0+$/, '').replace(/\.$/, '') : s;
}

export function pad2(n: number): string {
  return String(n).padStart(2, '0');
}

// Length and slicing by code points, like Python str.
export function pyLen(s: string): number {
  let n = 0;
  for (const _ of s) n++;
  return n;
}

export function pySlice(s: string, end: number): string {
  return Array.from(s).slice(0, end).join('');
}
