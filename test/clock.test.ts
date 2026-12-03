import { describe, expect, it } from 'vitest';
import { cycleBounds, fromLocal, monthBounds, toIso, todayBounds, weekBounds } from '../src/core/clock.ts';

const TZ = 'Europe/Kyiv';
const at = (iso: string) => Date.parse(iso);
const iso = ([a, b]: [number, number]) => [toIso(a), toIso(b)];

describe('Kyiv calendar', () => {
  it('day around the October DST change is 25 hours long', () => {
    expect(iso(todayBounds(TZ, at('2026-10-25T09:00:00Z')))).toEqual([
      '2026-10-24T21:00:00+00:00',
      '2026-10-25T22:00:00+00:00',
    ]);
  });

  it('week starts on Monday', () => {
    expect(iso(weekBounds(TZ, at('2026-11-01T12:00:00Z')))).toEqual([
      '2026-10-25T22:00:00+00:00',
      '2026-11-01T22:00:00+00:00',
    ]);
  });

  it('month rolls over the year end', () => {
    expect(iso(monthBounds(TZ, at('2026-12-31T21:59:59Z')))).toEqual([
      '2026-11-30T22:00:00+00:00',
      '2026-12-31T22:00:00+00:00',
    ]);
  });

  it('pay day 31 is clamped to the last day of a short month', () => {
    expect(iso(cycleBounds(TZ, 31, at('2027-02-28T10:00:00Z')))).toEqual([
      '2027-02-27T22:00:00+00:00',
      '2027-03-30T21:00:00+00:00',
    ]);
    expect(iso(cycleBounds(TZ, 31, at('2027-02-27T10:00:00Z')))).toEqual([
      '2027-01-30T22:00:00+00:00',
      '2027-02-27T22:00:00+00:00',
    ]);
  });

  it('resolves a repeated local hour to its first occurrence', () => {
    expect(toIso(fromLocal(TZ, 2026, 10, 25, 3, 30))).toBe('2026-10-25T00:30:00+00:00');
  });

  it('resolves a skipped local hour with the earlier offset', () => {
    expect(toIso(fromLocal(TZ, 2027, 3, 28, 3, 30))).toBe('2027-03-28T01:30:00+00:00');
  });
});
