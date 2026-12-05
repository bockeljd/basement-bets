export const normalizeAccountKey = (rawAcc) => {
  const s = String(rawAcc || '').trim().toLowerCase();
  if (!s || s === 'primary' || s === 'main' || s === '1') return 'Main';
  if (s === 'secondary' || s === 'user2' || s === '2') return 'User2';
  return String(rawAcc || '').trim();
};

export const parseSyncTimestampMs = (ts) => {
  if (!ts) return null;
  const raw = String(ts).trim();
  if (!raw) return null;
  if (/^\d{4}-\d{2}-\d{2}$/.test(raw)) {
    const [y, m, d] = raw.split('-').map(Number);
    const dt = new Date(Date.UTC(y, m - 1, d, 0, 0, 0));
    return Number.isNaN(dt.getTime()) ? null : { ms: dt.getTime(), dateOnly: true, y, m, d };
  }
  // Naive ISO/Postgres timestamps (no Z or ±HH:MM offset) are stored in UTC — treat them as UTC
  let iso = raw.replace(' ', 'T');
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(iso) && !/(Z|[+-]\d{2}:?\d{2})$/i.test(iso)) {
    iso = `${iso}Z`;
  }
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return null;
  return { ms: dt.getTime(), dateOnly: false };
};

export const formatSyncDateLabel = (ts) => {
  if (!ts) return 'Never synced';
  const parsed = parseSyncTimestampMs(ts);
  if (!parsed) return String(ts).slice(0, 16);
  if (parsed.dateOnly) {
    const dt = new Date(Date.UTC(parsed.y, parsed.m - 1, parsed.d, 12, 0, 0));
    return dt.toLocaleDateString('en-US', {
      timeZone: 'America/New_York',
      month: 'short',
      day: 'numeric',
      year: 'numeric',
    });
  }
  return new Date(parsed.ms).toLocaleString('en-US', {
    timeZone: 'America/New_York',
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
    timeZoneName: 'short',
  });
};

export const getAccountLastSync = (provName, accId, accRow, allBets = []) => {
  const targetProv = String(provName || '').trim().toLowerCase();
  const targetAcc = normalizeAccountKey(accId);
  const candidates = [];
  if (accRow?.last_sync_at) candidates.push(accRow.last_sync_at);
  if (accRow?.captured_at) candidates.push(accRow.captured_at);

  for (const b of allBets || []) {
    const bProv = String(b?.provider || '').trim().toLowerCase();
    if (!bProv || bProv !== targetProv) continue;
    const bAcc = normalizeAccountKey(b?.account_id);
    if (bAcc !== targetAcc) continue;
    if (b?.category && String(b.category).toLowerCase() === 'transaction') continue;
    const ts = b?.created_at || b?.date_et || b?.date;
    if (ts) candidates.push(ts);
  }

  let best = null;
  let bestParsed = null;
  for (const cand of candidates) {
    const parsed = parseSyncTimestampMs(cand);
    if (!parsed) continue;
    if (
      !bestParsed ||
      parsed.ms > bestParsed.ms ||
      (parsed.ms === bestParsed.ms && !parsed.dateOnly && bestParsed.dateOnly)
    ) {
      best = cand;
      bestParsed = parsed;
    }
  }
  return best;
};
