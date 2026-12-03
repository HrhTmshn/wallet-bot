import { fixed2 } from './num.ts';

export const NBSP = ' ';

// Same escaping as Python html.escape(text, quote=True).
export function esc(text: string): string {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#x27;');
}

export function hideMoney(token: string, hide: boolean): string {
  return hide ? `<tg-spoiler>${token}</tg-spoiler>` : token;
}

// NBSP keeps the currency from wrapping onto its own line on narrow screens.
export function fmtMoney(value: number, currency: string): string {
  return `${fixed2(value)}${NBSP}${currency}`;
}

export function money(value: number, currency: string, hide: boolean): string {
  return hideMoney(fmtMoney(value, currency), hide);
}
