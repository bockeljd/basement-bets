(() => {
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  function showToast(text, isError = false) {
    const prev = document.getElementById('bb-ext-toast');
    if (prev && prev.parentNode) prev.parentNode.removeChild(prev);
    if (!document.body) return;

    const toast = document.createElement('div');
    toast.id = 'bb-ext-toast';
    toast.style.cssText = [
      'position:fixed',
      'top:16px',
      'right:16px',
      'z-index:2147483647',
      'background:#0f172a',
      `color:${isError ? '#fecaca' : '#6ee7b7'}`,
      `border:1px solid ${isError ? '#ef4444' : '#10b981'}`,
      'padding:10px 14px',
      'border-radius:10px',
      'font:600 12px/1.4 system-ui,sans-serif',
      'box-shadow:0 10px 25px rgba(0,0,0,0.45)',
      'max-width:320px',
    ].join(';');
    toast.textContent = text;
    document.body.appendChild(toast);
    setTimeout(() => {
      if (toast.parentNode) toast.parentNode.removeChild(toast);
    }, 3500);
  }

  function extractPageTransactions(prov) {
    const out = [];
    const seen = {};
    const dateRe = /(\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}\/\d{1,2}\/\d{2,4}\b|\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2},?\s+\d{2,4}\b)/i;
    const amtRe = /([+-]?\s*\$\s*[0-9,]+(?:\.\d{2})?)/;
    const skipRe = /\b(wager|bet placed|payout|winnings|bonus|promo|crown|free bet|profit boost)\b/i;
    const nodes = document.querySelectorAll('tr,[role="row"],[data-testid*="transaction" i],[class*="transaction" i],[class*="history" i] li');
    nodes.forEach((el) => {
      const t = (el.innerText || '').replace(/\s+/g, ' ').trim();
      if (!t || t.length < 12 || t.length > 320 || skipRe.test(t)) return;
      const tl = t.toLowerCase();
      const typ = tl.includes('withdraw') ? 'Withdrawal' : tl.includes('deposit') ? 'Deposit' : null;
      if (!typ) return;
      const dm = t.match(dateRe);
      const am = t.match(amtRe);
      if (!dm || !am) return;
      const val = parseFloat(am[1].replace(/[^0-9.]/g, ''));
      if (!val || val < 1) return;
      const k = `${typ}|${dm[1]}|${val.toFixed(2)}`;
      if (seen[k]) return;
      seen[k] = true;
      out.push({
        provider: prov,
        type: typ,
        date: dm[1],
        amount: typ === 'Withdrawal' ? -val : val,
        description: `${prov} ${typ} (Extension Sync)`,
      });
    });
    return out;
  }

  function readCashBalanceStrict() {
    try {
      const sels = [
        '[data-testid*="cash-balance" i]',
        '[data-test-id*="cash-balance" i]',
        '[class*="cash-balance" i]',
        '[aria-label*="cash balance" i]',
      ];
      const bad = /bonus|promo|reward|crown|dk\s*dollar|free|boost|bet\s*\$|get\s*\$|deposit|withdraw|total|combined/i;
      for (const sel of sels) {
        const els = document.querySelectorAll(sel);
        for (const el of els) {
          const txt = (el.innerText || '').trim();
          if (!txt || txt.length > 60 || bad.test(txt)) continue;
          const m = txt.match(/\$([0-9,]+\.\d{2})/);
          if (m) return parseFloat(m[1].replace(/,/g, ''));
        }
      }
    } catch {
      // ignore
    }
    return null;
  }

  function readDkTxnTableBalance(rawText) {
    try {
      const tables = document.querySelectorAll('table');
      for (const tbl of tables) {
        const ths = tbl.querySelectorAll('thead th,tr:first-child th');
        let balIdx = -1;
        for (let h = 0; h < ths.length; h += 1) {
          if (/\bbalance\b/i.test((ths[h].innerText || '').trim())) {
            balIdx = h;
            break;
          }
        }
        if (balIdx === -1) continue;
        const rows = tbl.querySelectorAll('tbody tr');
        for (const row of rows) {
          const tds = row.querySelectorAll('td');
          if (tds.length > balIdx) {
            const m = (tds[balIdx].innerText || '').match(/\$([0-9,]+\.\d{2})/);
            if (m) return parseFloat(m[1].replace(/,/g, ''));
          }
        }
      }
      const m2 = rawText.match(/[+-]\s*\$\s*[0-9,]+\.\d{2}\s+\$([0-9,]+\.\d{2})/);
      if (m2) return parseFloat(m2[1].replace(/,/g, ''));
    } catch {
      // ignore
    }
    return null;
  }

  function findFanDuelToken() {
    try {
      const stores = [localStorage, sessionStorage];
      for (const store of stores) {
        for (let i = 0; i < store.length; i += 1) {
          const v = store.getItem(store.key(i)) || '';
          if (v.includes('eyJ') && v.length < 4000) {
            const m = v.match(/eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}/);
            if (m) return m[0];
          }
        }
      }
    } catch {
      // ignore
    }
    return '';
  }

  async function extractFanDuelPayload(force) {
    const isTxnPage = /transaction|financial|statement|wallet|cashier/i.test(location.href);
    const tok = findFanDuelToken();
    const hostMatch = location.hostname.match(/^([a-z0-9-]+)\.sportsbook\.fanduel\.com/i);
    const region = hostMatch && hostMatch[1] && hostMatch[1] !== 'sportsbook' ? hostMatch[1] : 'il';
    const headers = { 'X-Application': 'FhMFpcPWXMeyZxOx', Accept: 'application/json' };
    if (tok) headers['X-Auth-Token'] = tok;

    const fetchFd = async (settled) => {
      const url = `https://sbapi.${region}.sportsbook.fanduel.com/api/mybets/v1/getBetHistory?isSettled=${
        settled ? 'true' : 'false'
      }&fromRecord=1&toRecord=${settled ? 100 : 50}&sortDir=DESC&sortParam=${
        settled ? 'SETTLEMENT_DATE' : 'PLACED_DATE'
      }&adaptiveTokenEnabled=false&_ak=FhMFpcPWXMeyZxOx`;
      try {
        const res = await fetch(url, { credentials: 'include', headers });
        return res.ok ? await res.json() : null;
      } catch {
        return null;
      }
    };

    const [openRes, settledRes] = await Promise.all([fetchFd(false), fetchFd(true)]);
    const rawBets = [];
    if (openRes && Array.isArray(openRes.bets)) rawBets.push(...openRes.bets);
    if (settledRes && Array.isArray(settledRes.bets)) rawBets.push(...settledRes.bets);

    const apiBets = rawBets.map((b) => {
      const legs = b.legs || [];
      const desc = [];
      const evs = [];
      let sport = 'Unknown';
      let odds = null;
      const isLive = Boolean(b.isInPlay || b.inPlay);
      legs.forEach((l) => {
        (l.parts || []).forEach((p) => {
          if (p.selectionName) {
            desc.push(p.selectionName + (p.eventMarketDescription ? ` (${p.eventMarketDescription})` : ''));
          }
          if (p.eventDescription && !evs.includes(p.eventDescription)) {
            evs.push(p.eventDescription);
          }
          if (p.competitionName) sport = p.competitionName;
          if (
            legs.length === 1 &&
            (l.parts || []).length === 1 &&
            /^(SGL|SINGLE|STRAIGHT)$/i.test(b.betType || 'Straight') &&
            p.americanPrice !== undefined
          ) {
            odds = p.americanPrice;
          }
        });
      });
      const stake = parseFloat(b.currentSize || b.betPrice || b.stake || 0) || 0;
      let payout = parseFloat(b.payout || b.settledPayout || b.paid || 0) || 0;
      const st = b.isSettled === false ? 'PENDING' : b.settledResult || 'PENDING';
      if (st === 'LOSS') payout = 0;
      return {
        provider: 'FanDuel',
        external_id: b.betId || b.id || null,
        placed_at: b.placedDate || b.settledDate || '',
        sport,
        bet_type: b.betType || 'Straight',
        wager: stake,
        payout,
        profit: st === 'PENDING' ? 0 : payout - stake,
        status: st,
        description: evs.join(' / ') || desc.join(' | '),
        selection: desc.join(' | ') || evs.join(' / '),
        odds: (b.odds && b.odds.american) || odds,
        is_live: isLive,
        is_bonus: Boolean(b.isBonus || b.bonusBet),
      };
    });

    const rawText = (document.querySelector('main') || document.body)?.innerText || '';
    const bal = readCashBalanceStrict();
    const txns = extractPageTransactions('FanDuel');

    if (!apiBets.length && !txns.length && !isTxnPage && !rawText.includes('BET ID:')) {
      if (force) {
        return { error: 'No logged-in FanDuel bets detected. Open My Bets and make sure you are signed in.' };
      }
      return null;
    }

    return {
      _bb_sb_bundle: 1,
      provider: 'FanDuel',
      page_kind: isTxnPage ? 'transactions' : 'bets',
      api_bets: isTxnPage ? [] : apiBets,
      transactions: txns,
      raw_text: apiBets.length && !isTxnPage ? '' : rawText.slice(0, 180000),
      balance: isTxnPage ? null : bal,
      cash_only_balance: bal !== null && !isTxnPage,
    };
  }

  async function extractDraftKingsPayload(force) {
    const isMyBets = /\/mybets|\/my-bets/i.test(location.pathname);
    const isTxnPage =
      /transaction|financial|statement|wallet|cashier/i.test(location.href) ||
      /transaction history/i.test((document.body?.innerText || '').slice(0, 1200));

    if (!isMyBets && !isTxnPage) {
      if (force) {
        return { error: 'Open DraftKings My Bets or Transaction History first so slips can be read.' };
      }
      return null;
    }

    if (!isTxnPage) {
      try {
        const expAria = document.querySelectorAll(
          'button[aria-expanded="false"],[role="button"][aria-expanded="false"]'
        );
        for (const el of expAria) {
          const txt = (el.innerText || '').trim();
          if (/view\s+picks|show\s+picks|legs/i.test(txt)) {
            try {
              el.click();
            } catch {
              // ignore
            }
          }
        }
        const expanders = document.querySelectorAll('button,[role="button"],a,span,div');
        for (const el of expanders) {
          const txt = (el.children.length === 0 ? el.innerText || '' : '').trim();
          if (/^(view|show)\s+picks$/i.test(txt)) {
            try {
              el.click();
            } catch {
              // ignore
            }
          }
        }
        await sleep(1800);
      } catch {
        // ignore expansion failure
      }
    }

    const root = document.querySelector('main') || document.body;
    const cards = [];
    if (!isTxnPage && root) {
      const cardSels = [
        "[data-testid*='bet-card']",
        "[data-test-id*='bet-card']",
        "[class*='bet-card']",
        "[class*='BetCard']",
        "[data-testid*='bet']",
        "[data-test-id*='bet']",
      ];
      const els = [];
      cardSels.forEach((sel) => {
        root.querySelectorAll(sel).forEach((el) => {
          if (!els.includes(el)) els.push(el);
        });
      });
      const leafEls = els.filter((el) => !els.some((other) => other !== el && el.contains(other)));
      const seen = {};
      (leafEls.length ? leafEls : els).forEach((el) => {
        const t = (el.innerText || '').trim();
        if (!t || t.length < 45 || seen[t]) return;
        const dkIds = t.match(/DK\d{10,}/g) || [];
        if (dkIds.length > 1) return;
        const tl = t.toLowerCase();
        const hasOutcome = /\b(won|lost|void|push|cashed|open)\b|to win|payout/.test(tl);
        const hasMoney = /\$|usd/.test(tl);
        if (hasOutcome && hasMoney) {
          seen[t] = true;
          cards.push(t);
        }
      });
    }

    const rawText =
      !isTxnPage && cards.length
        ? cards.join('\n\n')
        : (document.body?.innerText || root?.innerText || '');
    const txns = extractPageTransactions('DraftKings');
    const bal = isTxnPage ? readDkTxnTableBalance(rawText) : readCashBalanceStrict();

    if ((!rawText || rawText.length < 40) && !txns.length) {
      if (force) {
        return { error: 'No DraftKings bets or transactions detected yet on this page.' };
      }
      return null;
    }

    return {
      _bb_sb_bundle: 1,
      provider: 'DraftKings',
      page_kind: isTxnPage ? 'transactions' : 'bets',
      transactions: txns,
      raw_text: rawText.slice(0, 180000),
      balance: bal,
      cash_only_balance: bal !== null,
    };
  }

  let syncInFlight = false;

  async function runExtraction(force = false) {
    if (syncInFlight) return { ok: true, skipped: true };
    syncInFlight = true;
    try {
      const host = location.hostname.toLowerCase();
      const extracted = host.includes('fanduel.com')
        ? await extractFanDuelPayload(force)
        : host.includes('draftkings.com')
          ? await extractDraftKingsPayload(force)
          : null;

      if (!extracted) return { ok: true, skipped: true };
      if (extracted.error) {
        if (force) showToast(extracted.error, true);
        return { ok: false, error: extracted.error };
      }

      const resp = await chrome.runtime.sendMessage({
        type: 'SYNC_PAYLOAD',
        payload: extracted,
        force,
      });

      if (resp?.ok && !resp?.skipped && resp?.data) {
        const d = resp.data;
        const accLabel = d.account_id === 'User2' ? 'Secondary' : 'Primary';
        const parts = [`${d.bets_saved ?? 0} bets`];
        if (d.transactions_saved > 0) parts.push(`${d.transactions_saved} txns`);
        if (d.balance_snapshot_saved) parts.push('balance');
        showToast(`Basement Bets (${accLabel}): Synced ${d.provider} (${parts.join(', ')})`);
      } else if (force && resp && !resp.ok) {
        showToast(resp.error || 'Sync failed', true);
      }
      return resp || { ok: false, error: 'No response from service worker' };
    } finally {
      syncInFlight = false;
    }
  }

  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (message?.type === 'EXTRACT_NOW') {
      (async () => {
        const result = await runExtraction(Boolean(message.force));
        sendResponse(result);
      })();
      return true;
    }
    return false;
  });

  async function maybeAutoSync() {
    try {
      const state = await chrome.runtime.sendMessage({ type: 'GET_STATE' });
      const cfg = state?.config;
      if (!cfg?.autoSyncEnabled || !cfg?.basementKey) return;
      await sleep(2200);
      await runExtraction(false);
    } catch {
      // ignore startup error
    }
  }

  let lastHref = location.href;
  setInterval(() => {
    if (location.href !== lastHref) {
      lastHref = location.href;
      void maybeAutoSync();
    }
  }, 2000);

  void maybeAutoSync();
})();
