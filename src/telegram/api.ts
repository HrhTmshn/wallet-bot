import type { InlineKeyboardMarkup, Message, User } from '@grammyjs/types';

export class TelegramError extends Error {
  constructor(
    readonly method: string,
    readonly code: number,
    readonly description: string,
  ) {
    super(`${method}: ${code} ${description}`);
  }
}

export type Params = Record<string, unknown>;

// A file uploaded with the request (charts).
export class InputFile {
  constructor(
    readonly data: Uint8Array,
    readonly filename: string,
  ) {}
}

// multipart/form-data: a top-level file goes under its own field name, files
// inside other values (media groups) as attach://<name>.
function formData(params: Params): FormData | null {
  const files: [string, InputFile][] = [];
  const attach = (v: unknown): unknown => {
    if (v instanceof InputFile) {
      const name = `file${files.length}`;
      files.push([name, v]);
      return `attach://${name}`;
    }
    if (Array.isArray(v)) return v.map(attach);
    if (v && typeof v === 'object') return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, attach(x)]));
    return v;
  };
  const form = new FormData();
  let any = false;
  for (const [key, value] of Object.entries(params)) {
    if (value instanceof InputFile) {
      form.append(key, new Blob([value.data]), value.filename);
      any = true;
      continue;
    }
    const before = files.length;
    const v = attach(value);
    any ||= files.length > before;
    form.append(key, typeof v === 'string' ? v : JSON.stringify(v));
  }
  for (const [name, f] of files) form.append(name, new Blob([f.data]), f.filename);
  return any ? form : null;
}

export interface Transport {
  call(method: string, params: Params): Promise<unknown>;
  download(filePath: string): Promise<Uint8Array>;
}

export class HttpTransport implements Transport {
  constructor(private readonly token: string) {}

  async call(method: string, params: Params): Promise<unknown> {
    const form = formData(params);
    const res = await fetch(`https://api.telegram.org/bot${this.token}/${method}`, {
      method: 'POST',
      ...(form ? { body: form } : { headers: { 'content-type': 'application/json' }, body: JSON.stringify(params) }),
    });
    const body = (await res.json()) as { ok: boolean; result?: unknown; error_code?: number; description?: string };
    if (!body.ok) throw new TelegramError(method, body.error_code ?? res.status, body.description ?? 'unknown error');
    return body.result;
  }

  async download(filePath: string): Promise<Uint8Array> {
    const res = await fetch(`https://api.telegram.org/file/bot${this.token}/${filePath}`);
    if (!res.ok) throw new TelegramError('download', res.status, res.statusText);
    return new Uint8Array(await res.arrayBuffer());
  }
}

// Methods that can make a sound; silent mode applies to them.
const NOTIFYING = new Set(['sendMessage', 'sendPhoto', 'sendMediaGroup', 'sendDocument']);

export type SilentLookup = (telegramChatId: number) => Promise<boolean>;

export interface SendOptions {
  parse_mode?: 'HTML';
  reply_markup?: InlineKeyboardMarkup;
  disable_notification?: boolean;
  reply_parameters?: { message_id: number; chat_id: number };
  message_thread_id?: number;
}

// Bot identity, fetched once per isolate (needed only for "/cmd@bot" mentions).
let me: User | null = null;

// Thin Bot API client. Every send gets disable_notification from the chat's
// silent mode unless the caller set it explicitly (proactive messages always ring).
export class Api {
  constructor(
    private readonly transport: Transport,
    private readonly silentFor: SilentLookup,
  ) {}

  async call<T = unknown>(method: string, params: Params): Promise<T> {
    if (NOTIFYING.has(method) && params.disable_notification === undefined && typeof params.chat_id === 'number') {
      params = { ...params, disable_notification: await this.silentFor(params.chat_id) };
    }
    return (await this.transport.call(method, params)) as T;
  }

  async getMe(): Promise<User> {
    me ??= await this.call<User>('getMe', {});
    return me;
  }

  sendMessage(chatId: number, text: string, opts: SendOptions = {}): Promise<Message.TextMessage> {
    return this.call('sendMessage', { chat_id: chatId, ...pick(opts, 'message_thread_id'), text, ...rest(opts) });
  }

  editMessageText(
    chatId: number,
    messageId: number,
    text: string,
    opts: { parse_mode?: 'HTML'; reply_markup?: InlineKeyboardMarkup | null } = {},
  ): Promise<Message.TextMessage> {
    const params: Params = { text, chat_id: chatId, message_id: messageId };
    if (opts.parse_mode) params.parse_mode = opts.parse_mode;
    if (opts.reply_markup) params.reply_markup = opts.reply_markup;
    return this.call('editMessageText', params);
  }

  sendPhoto(chatId: number, photo: InputFile, opts: PhotoOptions): Promise<Message.PhotoMessage> {
    return this.call('sendPhoto', { chat_id: chatId, photo, ...photoOpts(opts) });
  }

  sendMediaGroup(chatId: number, photos: { media: InputFile; opts: PhotoOptions }[]): Promise<Message[]> {
    return this.call('sendMediaGroup', {
      chat_id: chatId,
      media: photos.map((p) => ({ type: 'photo', media: p.media, ...photoOpts(p.opts) })),
    });
  }

  // Bot.download(): getFile, then the file itself.
  async download(fileId: string): Promise<Uint8Array> {
    const file = await this.call<{ file_path?: string }>('getFile', { file_id: fileId });
    if (!file.file_path) throw new TelegramError('getFile', 400, 'no file_path');
    return this.transport.download(file.file_path);
  }

  answerCallbackQuery(id: string, text?: string, showAlert?: boolean): Promise<true> {
    const params: Params = { callback_query_id: id };
    if (text !== undefined) params.text = text;
    if (showAlert) params.show_alert = true;
    return this.call('answerCallbackQuery', params);
  }
}

export interface PhotoOptions {
  caption?: string;
  parse_mode?: 'HTML';
  has_spoiler: boolean;
}

function photoOpts(o: PhotoOptions): Params {
  const out: Params = { has_spoiler: o.has_spoiler };
  if (o.caption !== undefined) out.caption = o.caption;
  if (o.parse_mode !== undefined) out.parse_mode = o.parse_mode;
  return out;
}

function pick(opts: SendOptions, key: keyof SendOptions): Params {
  return opts[key] === undefined ? {} : { [key]: opts[key] };
}

function rest(opts: SendOptions): Params {
  const out: Params = {};
  for (const key of ['parse_mode', 'disable_notification', 'reply_parameters', 'reply_markup'] as const) {
    if (opts[key] !== undefined) out[key] = opts[key];
  }
  return out;
}
