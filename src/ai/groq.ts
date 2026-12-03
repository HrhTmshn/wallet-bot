// GROQ: text (gpt-oss-120b, JSON mode) and Whisper, over its OpenAI-compatible REST API.
import { strip } from '../core/text.ts';
import { AIBadResponse, AIProviderDown, AIProviderError, AIRateLimited, type Budget, fetchAi, timeoutSignal } from './errors.ts';
import { buildSearchPrompt, buildUserPrompt, ADVICE_SYSTEM_PROMPT, SEARCH_SYSTEM_PROMPT, SYSTEM_PROMPT } from './prompts.ts';
import { withRetries } from './retry.ts';
import { type ChatContext, type Intent, parseIntent, parseSearchFilter, type SearchFilter, ValidationError } from './schemas.ts';

export const GROQ_MODEL = 'openai/gpt-oss-120b';
export const WHISPER_MODEL = 'whisper-large-v3';

const BASE = 'https://api.groq.com/openai/v1';

export interface ChatMessage {
  role: 'system' | 'user' | 'assistant';
  content: string;
}

export interface ChatRequest {
  messages: ChatMessage[];
  temperature: number;
  json: boolean;
}

// One chat completion; returns the message content (null if there is none).
export type GroqChat = (req: ChatRequest) => Promise<string | null>;

// One transcription; returns the raw text.
export type GroqTranscribe = (audio: Uint8Array, mime: string, lang: string) => Promise<string>;

function mapStatus(status: number, detail: string): Error {
  const msg = `Error code: ${status} - ${detail}`;
  if (status === 429) return new AIRateLimited(msg);
  if (status === 401 || status === 403 || status === 404) return new AIProviderDown(msg);
  return new AIProviderError(msg);
}

// Like the groq SDK: up to 2 quick retries on 408/409/429/5xx and network errors.
const SDK_RETRIES = 2;

function sdkRetryable(status: number): boolean {
  return status === 408 || status === 409 || status === 429 || status >= 500;
}

function sdkBackoffMs(attempt: number, retryAfter: string | null): number {
  const s = retryAfter === null ? NaN : Number(retryAfter);
  if (Number.isFinite(s) && s >= 0 && s <= 60) return s * 1000;
  return Math.min(500 * 2 ** attempt, 8000);
}

export function groqHttpChat(apiKey: string, budget: Budget): GroqChat {
  return async (req) => {
    const body = JSON.stringify({
      model: GROQ_MODEL,
      reasoning_effort: 'low',
      include_reasoning: false,
      messages: req.messages,
      ...(req.json ? { response_format: { type: 'json_object' } } : {}),
      temperature: req.temperature,
    });
    for (let attempt = 0; ; attempt++) {
      let res: Response;
      try {
        res = await fetchAi(`${BASE}/chat/completions`, {
          method: 'POST',
          headers: { authorization: `Bearer ${apiKey}`, 'content-type': 'application/json' },
          body,
          signal: timeoutSignal(budget, 60_000),
        });
      } catch (e) {
        if (attempt < SDK_RETRIES && budget.remainingMs() > 5000) {
          await budget.sleep(sdkBackoffMs(attempt, null));
          continue;
        }
        throw e;
      }
      if (res.ok) {
        const data = (await res.json()) as { choices?: { message?: { content?: string | null } }[] };
        return data.choices?.[0]?.message?.content ?? null;
      }
      const detail = await res.text();
      if (sdkRetryable(res.status) && attempt < SDK_RETRIES) {
        const wait = sdkBackoffMs(attempt, res.headers.get('retry-after'));
        if (budget.remainingMs() > wait + 5000) {
          await budget.sleep(wait);
          continue;
        }
      }
      throw mapStatus(res.status, detail);
    }
  };
}

export function groqHttpTranscribe(apiKey: string, budget: Budget): GroqTranscribe {
  return async (audio, mime, lang) => {
    const form = new FormData();
    form.append('model', WHISPER_MODEL);
    form.append('file', new Blob([audio], { type: mime }), 'voice.ogg');
    form.append('language', lang);
    form.append('response_format', 'text');
    form.append('temperature', '0.0');
    const res = await fetchAi(`${BASE}/audio/transcriptions`, {
      method: 'POST',
      headers: { authorization: `Bearer ${apiKey}` },
      body: form,
      signal: timeoutSignal(budget, 60_000),
    });
    const text = await res.text();
    if (!res.ok) throw mapStatus(res.status, text);
    return text;
  };
}

// The retry hint quotes the validation errors back to the model.
function hint(schema: string, e: ValidationError): ChatMessage {
  return {
    role: 'user',
    content:
      'Предыдущий ответ не прошёл валидацию. ' +
      `Верни СТРОГО валидный JSON по схеме ${schema}, ничего лишнего. ` +
      `Ошибка: [${e.errors.slice(0, 3).join(', ')}]`,
  };
}

async function content(chat: GroqChat, req: ChatRequest, empty: string): Promise<string> {
  const c = await chat(req);
  if (!c) throw new AIBadResponse(empty);
  return c;
}

async function validated<T>(chat: GroqChat, system: string, user: string, temperature: number, schema: string, parse: (s: string) => T): Promise<T> {
  const messages: ChatMessage[] = [
    { role: 'system', content: system },
    { role: 'user', content: user },
  ];
  const first = await content(chat, { messages, temperature, json: true }, 'empty response from groq');
  try {
    return parse(first);
  } catch (e) {
    if (!(e instanceof ValidationError)) throw e;
    console.warn(`${schema} mismatch on first try, retrying with hint: ${e.message}`);
    messages.push({ role: 'assistant', content: first }, hint(schema, e));
    const second = await content(chat, { messages, temperature, json: true }, 'empty response from groq');
    try {
      return parse(second);
    } catch (e2) {
      if (e2 instanceof ValidationError) throw new AIBadResponse(`schema mismatch after retry: ${e2.message}`);
      throw e2;
    }
  }
}

export class GroqText {
  constructor(private readonly chat: GroqChat) {}

  extract(text: string, ctx: ChatContext): Promise<Intent> {
    return validated(this.chat, SYSTEM_PROMPT, buildUserPrompt(text, ctx), 0.2, 'ExtractedIntent', parseIntent);
  }

  extractFilter(text: string, ctx: ChatContext): Promise<SearchFilter> {
    return validated(this.chat, SEARCH_SYSTEM_PROMPT, buildSearchPrompt(text, ctx), 0.1, 'SearchFilter', parseSearchFilter);
  }

  async advise(payload: string): Promise<string> {
    const messages: ChatMessage[] = [
      { role: 'system', content: ADVICE_SYSTEM_PROMPT },
      { role: 'user', content: payload },
    ];
    return strip(await content(this.chat, { messages, temperature: 0.4, json: false }, 'empty advice from groq'));
  }
}

export class GroqWhisper {
  constructor(
    private readonly transcribeOnce: GroqTranscribe,
    private readonly budget: Budget,
  ) {}

  async transcribe(audio: Uint8Array, mime = 'audio/ogg', lang = 'ru'): Promise<string> {
    return withRetries(async () => strip(await this.transcribeOnce(audio, mime, lang)), 'whisper', this.budget);
  }
}
