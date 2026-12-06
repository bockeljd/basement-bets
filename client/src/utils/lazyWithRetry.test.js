import { describe, expect, it, vi } from 'vitest';
import { isChunkLoadError, lazyWithRetry, loadWithRetry, reloadOnceForChunkError } from './lazyWithRetry';

const createMemoryStorage = () => {
  const store = new Map();
  return {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => {
      store.set(k, String(v));
    },
  };
};

describe('lazyWithRetry utilities', () => {
  it('recognizes dynamic import and chunk load failures across browsers', () => {
    expect(isChunkLoadError(new TypeError('Failed to fetch dynamically imported module: https://app/assets/X.js'))).toBe(true);
    expect(isChunkLoadError(new Error('Importing a module script failed.'))).toBe(true);
    expect(isChunkLoadError(new Error('error loading dynamically imported module'))).toBe(true);
    expect(isChunkLoadError(Object.assign(new Error('missing'), { name: 'ChunkLoadError' }))).toBe(true);
    expect(isChunkLoadError(new Error('Loading chunk 42 failed.'))).toBe(true);
    expect(isChunkLoadError(new Error('Loading CSS chunk styles-123 failed.'))).toBe(true);

    expect(isChunkLoadError(new TypeError("Cannot read properties of undefined (reading 'foo')"))).toBe(false);
    expect(isChunkLoadError(null)).toBe(false);
  });

  it('reloads once per 30-second cooldown window', () => {
    const storage = createMemoryStorage();
    const reload = vi.fn();

    expect(reloadOnceForChunkError({ storage, reload, now: 100000 })).toBe(true);
    expect(reload).toHaveBeenCalledTimes(1);

    // Within 30s -> suppressed
    expect(reloadOnceForChunkError({ storage, reload, now: 120000 })).toBe(false);
    expect(reload).toHaveBeenCalledTimes(1);

    // After 30s -> allowed again
    expect(reloadOnceForChunkError({ storage, reload, now: 130001 })).toBe(true);
    expect(reload).toHaveBeenCalledTimes(2);
  });

  it('invokes reload on chunk errors and rethrows non-chunk errors untouched', async () => {
    const storage = createMemoryStorage();
    const reload = vi.fn();

    const okMod = { default: () => null };
    await expect(loadWithRetry(() => Promise.resolve(okMod), { storage, reload, now: 1000 })).resolves.toBe(okMod);
    expect(reload).not.toHaveBeenCalled();

    // Chunk error triggers reload and keeps the promise pending so ErrorBoundary does not flash
    let settled = false;
    const pending = loadWithRetry(
      () => Promise.reject(new TypeError('Failed to fetch dynamically imported module: /assets/ModelLogicDialog.js')),
      { storage, reload, now: 2000 }
    ).then(
      () => { settled = true; },
      () => { settled = true; }
    );
    await Promise.resolve();
    await Promise.resolve();
    expect(reload).toHaveBeenCalledTimes(1);
    expect(settled).toBe(false);
    void pending;

    // Cooldown elapsed off; second chunk error within 30s rethrows so ErrorBoundary renders reload UI
    await expect(
      loadWithRetry(
        () => Promise.reject(new TypeError('Failed to fetch dynamically imported module: /assets/ModelLogicDialog.js')),
        { storage, reload, now: 5000 }
      )
    ).rejects.toThrow(/dynamically imported module/);

    // Non-chunk runtime error is never swallowed or converted into a reload
    const runtimeErr = new Error('Unexpected JSON response');
    await expect(loadWithRetry(() => Promise.reject(runtimeErr), { storage, reload, now: 60000 })).rejects.toBe(runtimeErr);
    expect(reload).toHaveBeenCalledTimes(1);

    // lazyWithRetry returns a React lazy component wrapper
    const LazyComp = lazyWithRetry(() => Promise.resolve(okMod));
    expect(LazyComp.$$typeof).toBe(Symbol.for('react.lazy'));
  });
});
