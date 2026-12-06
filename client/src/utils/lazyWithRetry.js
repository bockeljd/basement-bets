import { lazy } from 'react';

const RELOAD_TS_KEY = 'bb_chunk_reload_at';
const RELOAD_COOLDOWN_MS = 30000;

const CHUNK_ERROR_PATTERNS = [
  /failed to fetch dynamically imported module/i,
  /importing a module script failed/i,
  /error loading dynamically imported module/i,
  /chunkloaderror/i,
  /loading chunk [\w-]+ failed/i,
  /loading css chunk [\w-]+ failed/i,
];

/**
 * Return true when an error looks like a stale/missing Vite or JS module chunk failure.
 */
export const isChunkLoadError = (err) => {
  if (!err) return false;
  const text = `${err?.name || ''} ${err?.message || ''} ${String(err)}`;
  return CHUNK_ERROR_PATTERNS.some((re) => re.test(text));
};

/**
 * Trigger a full page reload at most once per 30-second window after a stale-chunk error.
 * Returns true if a reload was initiated, false if skipped due to cooldown or unavailable reload.
 */
export const reloadOnceForChunkError = ({ storage, reload, now } = {}) => {
  const targetStorage = storage ?? (typeof window !== 'undefined' ? window.sessionStorage : null);
  const doReload =
    reload ?? (typeof window !== 'undefined' && window.location ? () => window.location.reload() : null);
  const currentNow = typeof now === 'number' ? now : Date.now();

  if (typeof doReload !== 'function') return false;

  try {
    const lastRaw = targetStorage?.getItem?.(RELOAD_TS_KEY);
    if (lastRaw !== null && lastRaw !== undefined && lastRaw !== '') {
      const lastTs = Number(lastRaw);
      if (Number.isFinite(lastTs) && currentNow - lastTs >= 0 && currentNow - lastTs < RELOAD_COOLDOWN_MS) {
        return false;
      }
    }
    targetStorage?.setItem?.(RELOAD_TS_KEY, String(currentNow));
  } catch {
    // Ignore storage quota/privacy-mode errors and still proceed with reload.
  }

  doReload();
  return true;
};

/**
 * Execute a dynamic module import and reload once on stale-chunk fetch errors.
 */
export const loadWithRetry = (importer, opts) =>
  importer().catch((err) => {
    if (isChunkLoadError(err) && reloadOnceForChunkError(opts)) {
      return new Promise(() => {});
    }
    throw err;
  });

/**
 * React.lazy wrapper that recovers from stale deployment chunk URLs via a one-time page reload.
 */
export const lazyWithRetry = (importer) => lazy(() => loadWithRetry(importer));
