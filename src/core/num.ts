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
