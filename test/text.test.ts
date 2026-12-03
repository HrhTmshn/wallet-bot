import { expect, it } from 'vitest';
import { parseFloatPy, parseIntPy, splitFirst, splitWords, strip } from '../src/core/text.ts';
import { htmlText } from '../src/telegram/html.ts';

it('parses numbers like Python float() and int()', () => {
  expect(parseFloatPy(' 12.5 ')).toBe(12.5);
  expect(parseFloatPy('1_000')).toBe(1000);
  expect(parseFloatPy('1e2')).toBe(100);
  expect(parseFloatPy('.5')).toBe(0.5);
  expect(parseFloatPy('5.')).toBe(5);
  expect(parseFloatPy('-Infinity')).toBe(-Infinity);
  expect(parseFloatPy('nan')).toBeNaN();
  expect(parseFloatPy('1,5')).toBeNull();
  expect(parseFloatPy('_1')).toBeNull();
  expect(parseFloatPy('0x10')).toBeNull();
  expect(parseFloatPy('')).toBeNull();
  expect(parseIntPy('+7')).toBe(7);
  expect(parseIntPy('0_7')).toBe(7);
  expect(parseIntPy('7.0')).toBeNull();
  expect(parseIntPy('')).toBeNull();
});

it('splits and strips like Python str', () => {
  expect(strip('  x 　')).toBe('x');
  expect(strip('﻿x')).toBe('﻿x');
  expect(splitFirst('  /cmd   a  b ')).toEqual(['/cmd', 'a  b ']);
  expect(splitFirst('/cmd')).toEqual(['/cmd', null]);
  expect(splitFirst('   ')).toBeNull();
  expect(splitWords(' a  b\tc ')).toEqual(['a', 'b', 'c']);
});

it('turns entities back into HTML', () => {
  expect(htmlText('a <b> c', [{ type: 'code', offset: 2, length: 3 }])).toBe('a <code>&lt;b&gt;</code> c');
  expect(
    htmlText('😀 bold link', [
      { type: 'bold', offset: 3, length: 9 },
      { type: 'text_link', offset: 8, length: 4, url: 'https://x.y' },
    ]),
  ).toBe('😀 <b>bold <a href="https://x.y">link</a></b>');
});
