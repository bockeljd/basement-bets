const accMainBtn = document.getElementById('acc-main');
const accUser2Btn = document.getElementById('acc-user2');
const keyInput = document.getElementById('basement-key');
const originInput = document.getElementById('api-origin');
const autoSyncInput = document.getElementById('auto-sync');
const saveBtn = document.getElementById('save-btn');
const syncNowBtn = document.getElementById('sync-now-btn');
const statusMsg = document.getElementById('status-msg');
const dkStatus = document.getElementById('dk-status');
const fdStatus = document.getElementById('fd-status');

let selectedAccount = 'Main';

function setAccountUi(accountId) {
  selectedAccount = accountId === 'User2' ? 'User2' : 'Main';
  accMainBtn.classList.toggle('active', selectedAccount === 'Main');
  accUser2Btn.classList.toggle('active', selectedAccount === 'User2');
}

function setMessage(text, tone = '') {
  statusMsg.textContent = text || '';
  statusMsg.className = `msg ${tone}`.trim();
}

function formatSyncEntry(entry) {
  if (!entry) return 'Not synced yet';
  const when = entry.ts
    ? new Date(entry.ts).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' })
    : '';
  const acc = entry.accountId === 'User2' ? 'Secondary' : 'Primary';
  if (entry.error) {
    return `${acc} (${when}): ${entry.error}`;
  }
  const bits = [`${entry.betsSaved ?? 0} bets`];
  if (entry.txnsSaved > 0) bits.push(`${entry.txnsSaved} txns`);
  if (entry.balanceSaved) bits.push('bal');
  return `${acc} · ${when}\nSaved ${bits.join(', ')}`;
}

async function refreshState() {
  const res = await chrome.runtime.sendMessage({ type: 'GET_STATE' });
  if (!res?.ok) return;
  const cfg = res.config || {};
  setAccountUi(cfg.accountId);
  keyInput.value = cfg.basementKey || '';
  originInput.value = cfg.apiOrigin || 'https://basement-bets.vercel.app';
  autoSyncInput.checked = Boolean(cfg.autoSyncEnabled);

  const byBook = res.lastSyncByBook || {};
  dkStatus.textContent = formatSyncEntry(byBook.DraftKings);
  fdStatus.textContent = formatSyncEntry(byBook.FanDuel);
}

async function saveConfig() {
  const res = await chrome.runtime.sendMessage({
    type: 'SAVE_CONFIG',
    config: {
      accountId: selectedAccount,
      basementKey: keyInput.value,
      apiOrigin: originInput.value,
      autoSyncEnabled: autoSyncInput.checked,
    },
  });
  return res;
}

accMainBtn.addEventListener('click', () => setAccountUi('Main'));
accUser2Btn.addEventListener('click', () => setAccountUi('User2'));

saveBtn.addEventListener('click', async () => {
  saveBtn.disabled = true;
  try {
    const res = await saveConfig();
    if (res?.ok) {
      setMessage(
        `Saved (${selectedAccount === 'User2' ? 'Secondary' : 'Primary'}).`,
        'ok'
      );
      await refreshState();
    } else {
      setMessage(res?.error || 'Could not save settings.', 'err');
    }
  } finally {
    saveBtn.disabled = false;
  }
});

syncNowBtn.addEventListener('click', async () => {
  syncNowBtn.disabled = true;
  setMessage('Syncing open sportsbook tab...');
  try {
    await saveConfig();
    const res = await chrome.runtime.sendMessage({ type: 'SYNC_ACTIVE_TAB' });
    if (res?.ok && res?.skipped) {
      setMessage('Already up to date.', 'ok');
    } else if (res?.ok) {
      const d = res.data || {};
      const acc = d.account_id === 'User2' ? 'Secondary' : 'Primary';
      setMessage(
        `Synced ${d.provider || 'sportsbook'} (${acc}): ${d.bets_saved ?? 0} bets saved.`,
        'ok'
      );
    } else {
      setMessage(res?.error || 'Sync failed.', 'err');
    }
    await refreshState();
  } finally {
    syncNowBtn.disabled = false;
  }
});

void refreshState();
