import { AIRateLimited, type Budget } from './errors.ts';

// Pauses (seconds) before each retry of a transient failure.
export const RETRY_DELAYS = [3, 5, 7];

// A retry is skipped when the pause would leave less than this for the call itself.
const MIN_CALL_MS = 4000;

export async function withRetries<T>(call: () => Promise<T>, service: string, budget: Budget): Promise<T> {
  for (const delay of RETRY_DELAYS) {
    try {
      return await call();
    } catch (e) {
      if (!(e instanceof AIRateLimited)) throw e;
      if (budget.remainingMs() < delay * 1000 + MIN_CALL_MS) throw e;
      console.warn(`${service} transient failure, retry in ${delay}s: ${e.message}`);
      await budget.sleep(delay * 1000);
    }
  }
  return call();
}
