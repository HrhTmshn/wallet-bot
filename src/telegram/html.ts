// Message text + entities back to HTML, the way aiogram's Message.html_text does it.
import type { MessageEntity } from '@grammyjs/types';

function quote(s: string): string {
  return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

function tag(name: string, content: string, attrs = ''): string {
  return `<${name}${attrs}>${content}</${name}>`;
}

function apply(e: MessageEntity, text: string): string {
  switch (e.type) {
    case 'bold':
      return tag('b', text);
    case 'italic':
      return tag('i', text);
    case 'code':
      return tag('code', text);
    case 'underline':
      return tag('u', text);
    case 'strikethrough':
      return tag('s', text);
    case 'spoiler':
      return tag('tg-spoiler', text);
    case 'blockquote':
      return tag('blockquote', text);
    case 'expandable_blockquote':
      return tag('blockquote', text, ' expandable');
    case 'pre':
      return e.language ? tag('pre', tag('code', text, ` language="language-${e.language}"`)) : tag('pre', text);
    case 'text_mention':
      return tag('a', text, ` href="tg://user?id=${e.user.id}"`);
    case 'text_link':
      return tag('a', text, ` href="${e.url}"`);
    case 'custom_emoji':
      return tag('tg-emoji', text, ` emoji-id="${e.custom_emoji_id}"`);
    case 'bot_command':
    case 'url':
    case 'mention':
    case 'phone_number':
    case 'hashtag':
    case 'cashtag':
    case 'email':
      return text;
    default:
      return quote(text);
  }
}

// Offsets are in UTF-16 code units, which is what JS strings index by.
function unparse(text: string, entities: MessageEntity[], offset = 0, length?: number): string {
  const end = length ?? text.length;
  let out = '';
  for (let i = 0; i < entities.length; i++) {
    const e = entities[i]!;
    if (e.offset < offset) continue;
    if (e.offset > offset) out += quote(text.slice(offset, e.offset));
    const start = e.offset;
    offset = e.offset + e.length;
    const inner = entities.slice(i + 1).filter((x) => x.offset < offset);
    out += apply(e, unparse(text, inner, start, offset));
  }
  if (offset < end) out += quote(text.slice(offset, end));
  return out;
}

export function htmlText(text: string, entities: MessageEntity[] | undefined): string {
  const sorted = [...(entities ?? [])].sort((a, b) => a.offset - b.offset);
  return unparse(text, sorted);
}
