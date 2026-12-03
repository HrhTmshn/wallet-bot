// Gemini 2.5 Flash over REST: text fallback, search fallback, advice, receipts.
import { strip } from '../core/text.ts';
import { AIBadResponse, AIProviderDown, AIProviderError, AIRateLimited, type Budget, fetchAi, timeoutSignal } from './errors.ts';
import {
  ADVICE_SYSTEM_PROMPT,
  buildReceiptUserPrompt,
  buildSearchPrompt,
  buildUserPrompt,
  RECEIPT_SYSTEM_PROMPT,
  SEARCH_SYSTEM_PROMPT,
  SYSTEM_PROMPT,
} from './prompts.ts';
import { withRetries } from './retry.ts';
import { type ChatContext, type Intent, parseIntent, parseSearchFilter, type SearchFilter, ValidationError } from './schemas.ts';

export const GEMINI_MODEL = 'gemini-2.5-flash';

export type Part = { text: string } | { inlineData: { mimeType: string; data: string } };

export interface GenerateRequest {
  system: string;
  parts: Part[];
  temperature: number;
  schema?: 'ExtractedIntent' | 'SearchFilter';
}

// One generateContent call; returns the response text (null if there is none).
export type GeminiGenerate = (req: GenerateRequest) => Promise<string | null>;

const KIND = { type: 'STRING', enum: ['income', 'expense', 'saving', 'withdrawal'] };
const nullable = (s: object) => ({ ...s, nullable: true });

// What google-genai sends for the pydantic models.
const SCHEMAS = {
  ExtractedIntent: {
    type: 'OBJECT',
    properties: {
      transactions: {
        type: 'ARRAY',
        items: {
          type: 'OBJECT',
          properties: {
            kind: KIND,
            amount: { type: 'NUMBER' },
            category_name: { type: 'STRING' },
            is_new_category: { type: 'BOOLEAN', default: false },
            is_lump_sum: { type: 'BOOLEAN', default: false },
            occurred_at: nullable({ type: 'STRING', format: 'date-time' }),
            note: nullable({ type: 'STRING' }),
          },
          propertyOrdering: ['kind', 'amount', 'category_name', 'is_new_category', 'is_lump_sum', 'occurred_at', 'note'],
          required: ['kind', 'amount', 'category_name'],
        },
      },
      clarification_needed: nullable({ type: 'STRING' }),
      confidence: { type: 'NUMBER' },
    },
    propertyOrdering: ['transactions', 'clarification_needed', 'confidence'],
    required: ['confidence'],
  },
  SearchFilter: {
    type: 'OBJECT',
    properties: {
      note_keywords: { type: 'ARRAY', items: { type: 'STRING' } },
      amount_min: nullable({ type: 'NUMBER' }),
      amount_max: nullable({ type: 'NUMBER' }),
      date_start: nullable({ type: 'STRING', format: 'date-time' }),
      date_end: nullable({ type: 'STRING', format: 'date-time' }),
      category_name: nullable({ type: 'STRING' }),
      kind: nullable(KIND),
      clarification_needed: nullable({ type: 'STRING' }),
    },
    propertyOrdering: ['note_keywords', 'amount_min', 'amount_max', 'date_start', 'date_end', 'category_name', 'kind', 'clarification_needed'],
  },
};

function mapError(status: number, detail: string): Error {
  const msg = `${status} ${detail}`;
  if (status === 429) return new AIRateLimited(msg);
  // A revoked or invalid key comes back as 400, not 401.
  if (status === 401 || status === 403 || status === 404 || (status === 400 && detail.includes('API key'))) {
    return new AIProviderDown(msg);
  }
  if (status >= 500) return new AIRateLimited(`transient: ${msg}`);
  return new AIProviderError(msg);
}

interface GenerateResponse {
  candidates?: { content?: { parts?: { text?: string; thought?: boolean }[] } }[];
}

export function geminiHttpGenerate(apiKey: string, budget: Budget): GeminiGenerate {
  return async (req) => {
    const generationConfig: Record<string, unknown> = { temperature: req.temperature };
    if (req.schema) {
      generationConfig.responseMimeType = 'application/json';
      generationConfig.responseSchema = SCHEMAS[req.schema];
    }
    const res = await fetchAi(`https://generativelanguage.googleapis.com/v1beta/models/${GEMINI_MODEL}:generateContent`, {
      method: 'POST',
      headers: { 'x-goog-api-key': apiKey, 'content-type': 'application/json' },
      body: JSON.stringify({
        contents: [{ role: 'user', parts: req.parts }],
        systemInstruction: { role: 'user', parts: [{ text: req.system }] },
        generationConfig,
      }),
      signal: timeoutSignal(budget, 90_000),
    });
    if (!res.ok) throw mapError(res.status, await res.text());
    const data = (await res.json()) as GenerateResponse;
    const parts = data.candidates?.[0]?.content?.parts ?? [];
    const texts = parts.filter((p) => typeof p.text === 'string' && !p.thought).map((p) => p.text!);
    return texts.length ? texts.join('') : null;
  };
}

// Base64 without building one huge binary string.
export function base64(bytes: Uint8Array): string {
  let out = '';
  for (let i = 0; i < bytes.length; i += 0x8000) {
    out += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  }
  return btoa(out);
}

export class Gemini {
  constructor(
    private readonly generateOnce: GeminiGenerate,
    private readonly budget: Budget,
  ) {}

  private generate(req: GenerateRequest): Promise<string | null> {
    return withRetries(() => this.generateOnce(req), 'gemini', this.budget);
  }

  private async json<T>(req: GenerateRequest, empty: string, mismatch: string, parse: (s: string) => T): Promise<T> {
    const text = await this.generate(req);
    if (!text) throw new AIBadResponse(empty);
    try {
      return parse(text);
    } catch (e) {
      if (e instanceof ValidationError) throw new AIBadResponse(`${mismatch}: ${e.message}`);
      throw e;
    }
  }

  extract(text: string, ctx: ChatContext): Promise<Intent> {
    const req: GenerateRequest = { system: SYSTEM_PROMPT, parts: [{ text: buildUserPrompt(text, ctx) }], temperature: 0.2, schema: 'ExtractedIntent' };
    return this.json(req, 'empty response from gemini', 'schema mismatch', parseIntent);
  }

  extractFilter(text: string, ctx: ChatContext): Promise<SearchFilter> {
    const req: GenerateRequest = {
      system: SEARCH_SYSTEM_PROMPT,
      parts: [{ text: buildSearchPrompt(text, ctx) }],
      temperature: 0.1,
      schema: 'SearchFilter',
    };
    return this.json(req, 'empty response from gemini', 'search schema mismatch', parseSearchFilter);
  }

  parseReceipt(data: Uint8Array, mime: string, ctx: ChatContext): Promise<Intent> {
    const req: GenerateRequest = {
      system: RECEIPT_SYSTEM_PROMPT,
      parts: [{ inlineData: { mimeType: mime, data: base64(data) } }, { text: buildReceiptUserPrompt(ctx) }],
      temperature: 0.2,
      schema: 'ExtractedIntent',
    };
    return this.json(req, 'empty response from gemini receipt parser', 'schema mismatch', parseIntent);
  }

  async advise(payload: string): Promise<string> {
    const text = await this.generate({ system: ADVICE_SYSTEM_PROMPT, parts: [{ text: payload }], temperature: 0.4 });
    if (!text) throw new AIBadResponse('empty advice from gemini');
    return strip(text);
  }
}
