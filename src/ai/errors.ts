export class AIProviderError extends Error {}

// Busy, rate limited or a network blip: worth another try later.
export class AIRateLimited extends AIProviderError {}

export class AIBadResponse extends AIProviderError {}

// The service refuses for good: model removed, bad key, no access.
export class AIProviderDown extends AIProviderError {}

// Time left for AI calls in this update (the Worker may run ~30 s after the reply to Telegram).
export interface Budget {
  remainingMs(): number;
  sleep(ms: number): Promise<void>;
}

export function deadlineBudget(deadline: number): Budget {
  return {
    remainingMs: () => deadline - Date.now(),
    sleep: (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
  };
}

export function timeoutSignal(budget: Budget, capMs: number): AbortSignal {
  const ms = Math.min(capMs, budget.remainingMs());
  if (ms <= 0) throw new AIRateLimited('transient: out of time');
  return AbortSignal.timeout(ms);
}

// fetch that turns network failures and timeouts into AIRateLimited.
export async function fetchAi(url: string, init: RequestInit): Promise<Response> {
  try {
    return await fetch(url, init);
  } catch (e) {
    throw new AIRateLimited(`transient: ${e}`);
  }
}
