export const READABILITY_STORAGE_KEY = 'raise_readability_mode';
export const READABILITY_ATTR = 'data-readability';
export const READABILITY_VALUE = 'dyslexia';

export function getReadabilityMode(): boolean {
  if (typeof window === 'undefined') return false;
  try {
    return window.localStorage.getItem(READABILITY_STORAGE_KEY) === READABILITY_VALUE;
  } catch {
    return false;
  }
}

export function applyReadabilityMode(enabled: boolean): void {
  if (typeof document === 'undefined') return;
  const root = document.documentElement;
  if (enabled) {
    root.setAttribute(READABILITY_ATTR, READABILITY_VALUE);
  } else {
    root.removeAttribute(READABILITY_ATTR);
  }
}

export function setReadabilityMode(enabled: boolean): void {
  applyReadabilityMode(enabled);
  if (typeof window === 'undefined') return;
  try {
    if (enabled) {
      window.localStorage.setItem(READABILITY_STORAGE_KEY, READABILITY_VALUE);
    } else {
      window.localStorage.removeItem(READABILITY_STORAGE_KEY);
    }
  } catch {
    // Ignore storage quota or private-mode errors.
  }
}

export function initReadabilityMode(): boolean {
  const enabled = getReadabilityMode();
  applyReadabilityMode(enabled);
  return enabled;
}
