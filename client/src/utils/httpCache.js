// Very small client-side cache helper for GET endpoints.
// Goals:
// 1) Support If-None-Match revalidation (ETag) to avoid re-downloading large payloads.
// 2) Provide a fallback payload for "degraded mode" when the API/DB is unavailable.
//
// This intentionally avoids being a general caching framework.

const PREFIX = 'bb:httpcache:v1:';
const MEM_CACHE = new Map();

function stableStringify(obj) {
  if (!obj) return '';
  const keys = Object.keys(obj).sort();
  const out = {};
  keys.forEach((k) => {
    out[k] = obj[k];
  });
  return JSON.stringify(out);
}

export function cacheKey(url, params) {
  return PREFIX + url + ':' + stableStringify(params);
}

export function isCacheFresh(entry, maxAgeMs = 60000) {
  if (!entry?.at) return false;
  const t = Date.parse(entry.at);
  if (!Number.isFinite(t)) return false;
  return (Date.now() - t) < maxAgeMs;
}

export function loadCache(url, params) {
  const k = cacheKey(url, params);
  try {
    const raw = typeof localStorage !== 'undefined' ? localStorage.getItem(k) : null;
    if (raw === null) {
      const memOnly = MEM_CACHE.get(k);
      return (typeof localStorage === 'undefined' && memOnly) ? memOnly.parsed : null;
    }
    const hit = MEM_CACHE.get(k);
    if (hit && hit.raw === raw) {
      return hit.parsed;
    }
    const parsed = JSON.parse(raw);
    MEM_CACHE.set(k, { raw, parsed });
    return parsed;
  } catch {
    return MEM_CACHE.get(k)?.parsed || null;
  }
}

export function saveCache(url, params, payload, etag) {
  const k = cacheKey(url, params);
  const entry = {
    at: new Date().toISOString(),
    etag: etag || null,
    payload
  };
  try {
    const raw = JSON.stringify(entry);
    MEM_CACHE.set(k, { raw, parsed: entry });
    if (typeof localStorage !== 'undefined') {
      localStorage.setItem(k, raw);
    }
  } catch {
    MEM_CACHE.set(k, { raw: null, parsed: entry });
  }
}
