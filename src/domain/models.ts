export type ChatKind = 'private' | 'group' | 'supergroup' | 'channel';
export type ChatStatus = 'pending' | 'active' | 'blocked';
export type TxKind = 'income' | 'expense' | 'saving' | 'withdrawal';
export type TxSource = 'text' | 'voice' | 'receipt' | 'manual';

export interface Chat {
  id: number;
  telegramChatId: number;
  kind: ChatKind;
  title: string | null;
  status: ChatStatus;
  currency: string;
  timezone: string;
  createdAt: string;
  approvedAt: string | null;
  payDay: number | null;
  maxDailyPlan: number | null;
  hideAmounts: boolean;
  silent: boolean;
  hideSavings: boolean;
  chartTheme: string;
}

export interface Category {
  id: number;
  chatId: number;
  name: string;
  kind: TxKind;
  isArchived: boolean;
  createdAt: string;
}

export interface Transaction {
  id: number;
  chatId: number;
  categoryId: number;
  amount: number;
  kind: TxKind;
  occurredAt: number; // epoch ms
  source: TxSource;
  rawInput: string | null;
  aiConfidence: number | null;
  addedByTgUserId: number | null;
  createdAt: string;
  isLumpSum: boolean;
  note: string | null;
}
