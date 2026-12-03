// The slash menu: user commands in default order, plus admin commands for the admin chat.
export const USER_COMMANDS: [string, string][] = [
  ['balance', 'Где я по бюджету'],
  ['add', 'Добавить транзакцию вручную'],
  ['transactions', 'Транзакции: правка и удаление'],
  ['find', 'Найти транзакции словами'],
  ['day', 'Расходы за сегодня'],
  ['week', 'Отчёт за неделю'],
  ['month', 'Отчёт за цикл (месяц)'],
  ['savings', 'Баланс копилки'],
  ['chart', 'Графики и AI-разбор'],
  ['categories', 'Переименовать или удалить категории'],
  ['settings', 'Все настройки чата'],
  ['commands', 'Порядок команд в меню'],
  ['setpayday', 'День зарплаты для цикла'],
  ['maxplan', 'Потолок дневного плана'],
  ['help', 'Список команд и пояснения'],
  ['cancel', 'Отменить активный диалог'],
];

export const ADMIN_COMMANDS: [string, string][] = [
  ['chats', 'Список всех чатов со статусами'],
  ['block', 'Заблокировать чат: /block <id>'],
  ['unblock', 'Снять блокировку: /unblock <id>'],
  ['forget', 'Стереть чат из БД: /forget <id>'],
];

export const DESCRIPTIONS: Record<string, string> = Object.fromEntries([...USER_COMMANDS, ...ADMIN_COMMANDS]);

export function defaultOrder(isAdmin: boolean): string[] {
  const user = USER_COMMANDS.map(([n]) => n);
  return isAdmin ? [...user, ...ADMIN_COMMANDS.map(([n]) => n)] : user;
}

export function normalize(order: string[], isAdmin: boolean): string[] {
  const canonical = defaultOrder(isAdmin);
  const allowed = new Set(canonical);
  const seen = new Set<string>();
  const result: string[] = [];
  for (const name of order) {
    if (allowed.has(name) && !seen.has(name)) {
      result.push(name);
      seen.add(name);
    }
  }
  for (const name of canonical) if (!seen.has(name)) result.push(name);
  return result;
}

export function menuFor(order: string[], isAdmin: boolean): { command: string; description: string }[] {
  return normalize(order, isAdmin).map((n) => ({ command: n, description: DESCRIPTIONS[n]! }));
}

export function moveUp(order: string[], name: string, isAdmin: boolean): string[] {
  const o = normalize(order, isAdmin);
  const i = o.indexOf(name);
  if (i > 0) [o[i - 1], o[i]] = [o[i]!, o[i - 1]!];
  return o;
}

export function moveDown(order: string[], name: string, isAdmin: boolean): string[] {
  const o = normalize(order, isAdmin);
  const i = o.indexOf(name);
  if (i < o.length - 1) [o[i + 1], o[i]] = [o[i]!, o[i + 1]!];
  return o;
}

// rank is 1-based and clamped into [1, N].
export function setRank(order: string[], name: string, rank: number, isAdmin: boolean): string[] {
  const o = normalize(order, isAdmin);
  o.splice(o.indexOf(name), 1);
  const target = Math.max(1, Math.min(rank, o.length + 1));
  o.splice(target - 1, 0, name);
  return o;
}
