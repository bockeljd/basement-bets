import { config } from '../config';

const reportedKeys = new Set();
let listenersInstalled = false;

const shouldIgnoreMessage = (msg) => {
  const low = String(msg || '').trim().toLowerCase();
  if (!low) return true;
  if (low.includes('resizeobserver loop')) return true;
  if (low === 'script error.') return true;
  if (low.includes('aborted') || low.includes('canceled')) return true;
  if (low.includes('network error')) return true;
  return false;
};

export function reportClientError({
  message,
  errorType = 'FrontendError',
  stack = '',
  componentStack = '',
} = {}) {
  try {
    const cleanMsg = String(message || '').trim().slice(0, 400);
    if (shouldIgnoreMessage(cleanMsg)) return;
    const dedupeKey = `${errorType}:${cleanMsg.slice(0, 120)}`;
    if (reportedKeys.has(dedupeKey)) return;
    reportedKeys.add(dedupeKey);

    const endpoint = `${config.API_URL || ''}/api/client-errors`;
    const payload = {
      message: cleanMsg,
      error_type: String(errorType || 'FrontendError').slice(0, 64),
      stack: String(stack || '').slice(0, 300),
      component_stack: String(componentStack || '').slice(0, 300),
      url: typeof window !== 'undefined' ? window.location.pathname : '',
    };

    if (typeof fetch === 'function') {
      void fetch(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
        keepalive: true,
      }).catch(() => {});
    }
  } catch {
    // Never throw from error reporter
  }
}

export function installGlobalErrorListeners() {
  if (listenersInstalled || typeof window === 'undefined') return;
  listenersInstalled = true;

  window.addEventListener('error', (event) => {
    const err = event?.error;
    reportClientError({
      message: err?.message || event?.message || '',
      errorType: err?.name || 'WindowError',
      stack: err?.stack || '',
    });
  });

  window.addEventListener('unhandledrejection', (event) => {
    const reason = event?.reason;
    reportClientError({
      message: reason?.message || (typeof reason === 'string' ? reason : ''),
      errorType: reason?.name || 'UnhandledRejection',
      stack: reason?.stack || '',
    });
  });
}
