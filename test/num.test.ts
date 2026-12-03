import { describe, expect, it } from 'vitest';
import { fixed2, pyLen, pySlice, pySum } from '../src/core/num.ts';

describe('fixed2 matches Python format(x, ".2f")', () => {
  it.each([
    [0.125, '0.12'],
    [0.375, '0.38'],
    [1200.125, '1200.12'],
    [2.675, '2.67'],
    [-0.125, '-0.12'],
    [-0.001, '-0.00'],
    [-0, '-0.00'],
    [0, '0.00'],
    [76.5, '76.50'],
  ])('%s -> %s', (x, want) => {
    expect(fixed2(x)).toBe(want);
  });
});

it('pySum uses compensated summation like Python 3.12+', () => {
  expect(pySum([0.1, 0.2, 0.3])).toBe(0.6);
  expect(pySum([1e16, 1, -1e16])).toBe(1);
  expect(pySum([])).toBe(0);
});

it('counts and slices by code points', () => {
  expect(pyLen('ужин 🍕')).toBe(6);
  expect(pySlice('🍕🍕🍕', 2)).toBe('🍕🍕');
});
