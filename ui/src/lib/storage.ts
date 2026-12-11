/** sessionStorage access that never throws (storage can be blocked or full). */

export const TOKEN_KEY = "finguard.token";
export const MODE_KEY = "finguard.mode";

export function storageGet(key: string): string | null {
  try {
    return window.sessionStorage.getItem(key);
  } catch {
    return null;
  }
}

export function storageSet(key: string, value: string): void {
  try {
    window.sessionStorage.setItem(key, value);
  } catch {
    // Keeping the value in memory only is acceptable.
  }
}

export function storageRemove(key: string): void {
  try {
    window.sessionStorage.removeItem(key);
  } catch {
    // Nothing to clean up.
  }
}
