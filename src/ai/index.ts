// The AI services the bot uses, wired like the Python bot: GROQ first and
// Gemini as fallback for text, Whisper for voice, Gemini for receipts.
import { pad2, pyLen, pySlice } from '../core/num.ts';
import { toLocal } from '../core/clock.ts';
import { AIProviderDown, AIProviderError, type Budget } from './errors.ts';
import { Gemini, GEMINI_MODEL, type GeminiGenerate } from './gemini.ts';
import { GROQ_MODEL, GroqText, GroqWhisper, WHISPER_MODEL, type GroqChat, type GroqTranscribe } from './groq.ts';
import type { ChatContext, Intent, SearchFilter } from './schemas.ts';

export interface Ai {
  extract(text: string, ctx: ChatContext): Promise<Intent>;
  extractFilter(text: string, ctx: ChatContext): Promise<SearchFilter>;
  transcribe(audio: Uint8Array, mime: string): Promise<string>;
  parseReceipt(data: Uint8Array, mime: string, ctx: ChatContext): Promise<Intent>;
  advise(payload: string): Promise<string>;
}

export interface AiTransports {
  groqChat: GroqChat;
  groqTranscribe: GroqTranscribe;
  geminiGenerate: GeminiGenerate;
}

// Tells the admin, at most once a day per service, that an AI service refuses for good.
export class DownAlerts {
  constructor(
    private readonly db: D1Database,
    private readonly tz: string,
    private readonly now: () => number,
    private readonly send: (text: string) => Promise<unknown>,
  ) {}

  async report(service: string, err: Error): Promise<void> {
    console.error(`ai service down: ${service}: ${err.message}`);
    const l = toLocal(this.now(), this.tz);
    const today = `${l.year}-${pad2(l.month)}-${pad2(l.day)}`;
    const res = await this.db
      .prepare(
        `INSERT INTO ai_down_alerts (service, sent_on) VALUES (?, ?)
         ON CONFLICT (service) DO UPDATE SET sent_on = excluded.sent_on WHERE sent_on != excluded.sent_on`,
      )
      .bind(service, today)
      .run();
    if (!res.meta.changes) return;
    let detail = err.message;
    if (pyLen(detail) > 300) detail = pySlice(detail, 300) + '…';
    const text =
      `⚠️ AI-сервис не работает: ${service}\n\n` +
      `Ошибка: ${detail}\n\n` +
      'Это не временный сбой: модель убрали, ключ не принят или нет доступа. ' +
      'Если есть запасной сервис, бот работает через него. ' +
      'Следующее напоминание — не раньше завтра.';
    try {
      await this.send(text);
    } catch (e) {
      console.error(`failed to send down alert for ${service}: ${e}`);
    }
  }
}

function watched<A extends unknown[], R>(fn: (...args: A) => Promise<R>, service: string, alerts: DownAlerts) {
  return async (...args: A): Promise<R> => {
    try {
      return await fn(...args);
    } catch (e) {
      if (e instanceof AIProviderDown) await alerts.report(service, e);
      throw e;
    }
  };
}

function withFallback<A extends unknown[], R>(what: string, primary: (...a: A) => Promise<R>, fallback: (...a: A) => Promise<R>) {
  return async (...args: A): Promise<R> => {
    try {
      return await primary(...args);
    } catch (e) {
      if (!(e instanceof AIProviderError)) throw e;
      console.warn(`${what} primary failed (${e.constructor.name}), falling back: ${e.message}`);
      return fallback(...args);
    }
  };
}

export function makeAi(t: AiTransports, budget: Budget, alerts: DownAlerts): Ai {
  const groq = new GroqText(t.groqChat);
  const whisper = new GroqWhisper(t.groqTranscribe, budget);
  const gemini = new Gemini(t.geminiGenerate, budget);
  const groqName = `GROQ · ${GROQ_MODEL}`;
  const geminiName = `Gemini · ${GEMINI_MODEL}`;
  return {
    extract: withFallback(
      'extract',
      watched(groq.extract.bind(groq), groqName, alerts),
      watched(gemini.extract.bind(gemini), geminiName, alerts),
    ),
    extractFilter: withFallback(
      'search',
      watched(groq.extractFilter.bind(groq), groqName, alerts),
      watched(gemini.extractFilter.bind(gemini), geminiName, alerts),
    ),
    transcribe: watched((audio: Uint8Array, mime: string) => whisper.transcribe(audio, mime), `GROQ · ${WHISPER_MODEL}`, alerts),
    parseReceipt: watched(gemini.parseReceipt.bind(gemini), `Gemini (чеки) · ${GEMINI_MODEL}`, alerts),
    advise: withFallback(
      'advice',
      watched(groq.advise.bind(groq), groqName, alerts),
      watched(gemini.advise.bind(gemini), geminiName, alerts),
    ),
  };
}
