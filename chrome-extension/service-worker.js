const DEFAULT_CONFIG = {
  apiOrigin: 'https://basement-bets.vercel.app',
  accountId: 'Main',
  basementKey: '',
  autoSyncEnabled: true,
};

const PERIODIC_ALARM = 'periodic-sync';
const CLEAR_BADGE_ALARM = 'clear-badge';
const DEDUPE_WINDOW_MS = 3 * 60 * 1000;

async function getConfig() {
  const { config = {} } = await chrome.storage.local.get('config');
  return { ...DEFAULT_CONFIG, ...config };
}

async function getLastSyncByBook() {
  const { lastSyncByBook = {} } = await chrome.storage.local.get('lastSyncByBook');
  return lastSyncByBook;
}

function hashString(str) {
  let hash = 2166136261;
  for (let i = 0; i < str.length; i += 1) {
    hash ^= str.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  return (hash >>> 0).toString(16);
}

async function flashBadge(text, color) {
  try {
    await chrome.action.setBadgeBackgroundColor({ color });
    await chrome.action.setBadgeText({ text });
    await chrome.alarms.create(CLEAR_BADGE_ALARM, { when: Date.now() + 6000 });
  } catch {
    // ignore badge errors
  }
}

async function ensureAlarms() {
  const existing = await chrome.alarms.get(PERIODIC_ALARM);
  if (!existing) {
    await chrome.alarms.create(PERIODIC_ALARM, { periodInMinutes: 15 });
  }
}

chrome.runtime.onInstalled.addListener(async () => {
  await ensureAlarms();
});

chrome.runtime.onStartup.addListener(async () => {
  await ensureAlarms();
});

chrome.alarms.onAlarm.addListener(async (alarm) => {
  if (alarm.name === CLEAR_BADGE_ALARM) {
    try {
      await chrome.action.setBadgeText({ text: '' });
    } catch {
      // ignore
    }
    return;
  }

  if (alarm.name === PERIODIC_ALARM) {
    const config = await getConfig();
    if (!config.autoSyncEnabled || !config.basementKey) return;

    const tabs = await chrome.tabs.query({
      url: ['https://*.draftkings.com/*', 'https://*.fanduel.com/*'],
    });
    for (const tab of tabs) {
      if (!tab.id) continue;
      try {
        await chrome.tabs.sendMessage(tab.id, { type: 'EXTRACT_NOW', force: false });
      } catch {
        // Tab may not have an active content script yet
      }
    }
  }
});

async function handleSyncPayload(rawPayload, force = false) {
  const config = await getConfig();
  if (!config.basementKey) {
    return {
      ok: false,
      error: 'Set your Basement Bets password in the extension popup first.',
    };
  }

  const provider = rawPayload?.provider === 'FanDuel' ? 'FanDuel' : 'DraftKings';
  const accountId = config.accountId === 'User2' ? 'User2' : 'Main';
  const payload = {
    ...rawPayload,
    provider,
    account_id: accountId,
    source: `${provider.toLowerCase()}_extension`,
  };

  const payloadHash = hashString(JSON.stringify(payload));
  const lastSyncByBook = await getLastSyncByBook();
  const prev = lastSyncByBook[provider];
  if (
    !force &&
    prev &&
    prev.hash === payloadHash &&
    prev.accountId === accountId &&
    Date.now() - (prev.ts || 0) < DEDUPE_WINDOW_MS
  ) {
    return { ok: true, skipped: true };
  }

  const baseUrl = String(config.apiOrigin || DEFAULT_CONFIG.apiOrigin).replace(/\/+$/, '');
  try {
    const res = await fetch(`${baseUrl}/api/sync/browser-payload`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-BASEMENT-KEY': config.basementKey,
      },
      body: JSON.stringify(payload),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data?.detail || data?.message || `HTTP ${res.status}`);
    }

    lastSyncByBook[provider] = {
      ts: Date.now(),
      accountId,
      betsSaved: Number(data.bets_saved ?? 0),
      betsInserted: Number(data.bets_inserted ?? 0),
      betsUpdated: Number(data.bets_updated ?? 0),
      txnsSaved: Number(data.transactions_saved ?? 0),
      balanceSaved: Boolean(data.balance_snapshot_saved),
      hash: payloadHash,
      error: null,
    };
    await chrome.storage.local.set({ lastSyncByBook });
    await flashBadge('OK', '#10b981');
    return { ok: true, data };
  } catch (err) {
    const message = err?.message || 'Sync failed';
    lastSyncByBook[provider] = {
      ...(prev || {}),
      ts: Date.now(),
      accountId,
      error: message,
    };
    await chrome.storage.local.set({ lastSyncByBook });
    await flashBadge('!', '#ef4444');
    return { ok: false, error: message };
  }
}

async function handleSyncActiveTab() {
  const [activeTab] = await chrome.tabs.query({ active: true, currentWindow: true });
  let targetTab = activeTab;
  const isSportsbookUrl = (url) =>
    typeof url === 'string' &&
    (url.includes('draftkings.com') || url.includes('fanduel.com'));

  if (!targetTab || !isSportsbookUrl(targetTab.url)) {
    const sbTabs = await chrome.tabs.query({
      url: ['https://*.draftkings.com/*', 'https://*.fanduel.com/*'],
    });
    targetTab = sbTabs[0];
  }

  if (!targetTab?.id) {
    return {
      ok: false,
      error: 'Open DraftKings or FanDuel My Bets in Chrome first.',
    };
  }

  try {
    const resp = await chrome.tabs.sendMessage(targetTab.id, {
      type: 'EXTRACT_NOW',
      force: true,
    });
    return resp || { ok: false, error: 'No response from sportsbook tab. Reload the page and retry.' };
  } catch {
    return {
      ok: false,
      error: 'Reload your DraftKings/FanDuel tab once so the extension attaches.',
    };
  }
}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  (async () => {
    try {
      if (message?.type === 'GET_STATE') {
        const config = await getConfig();
        const lastSyncByBook = await getLastSyncByBook();
        sendResponse({ ok: true, config, lastSyncByBook });
        return;
      }

      if (message?.type === 'SAVE_CONFIG') {
        const prev = await getConfig();
        const next = {
          ...prev,
          ...(message.config || {}),
        };
        next.accountId = next.accountId === 'User2' ? 'User2' : 'Main';
        next.apiOrigin = String(next.apiOrigin || DEFAULT_CONFIG.apiOrigin).trim() || DEFAULT_CONFIG.apiOrigin;
        next.basementKey = String(next.basementKey || '').trim();
        next.autoSyncEnabled = Boolean(next.autoSyncEnabled);
        await chrome.storage.local.set({ config: next });
        sendResponse({ ok: true, config: next });
        return;
      }

      if (message?.type === 'SYNC_PAYLOAD') {
        const result = await handleSyncPayload(message.payload, Boolean(message.force));
        sendResponse(result);
        return;
      }

      if (message?.type === 'SYNC_ACTIVE_TAB') {
        const result = await handleSyncActiveTab();
        sendResponse(result);
        return;
      }

      sendResponse({ ok: false, error: 'Unknown message type' });
    } catch (err) {
      sendResponse({ ok: false, error: err?.message || 'Extension error' });
    }
  })();
  return true;
});
