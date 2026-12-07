import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Info, Upload, X, CheckCircle2, AlertCircle, Bookmark, Copy, ExternalLink, Clock, ChevronRight } from 'lucide-react';
import api from '../../api/axios';
import { buildKenpomBookmarklet } from './todayHelpers';

const FEED_LABELS = {
  torvik: 'BartTorvik',
  kenpom: 'KenPom',
  haslametrics: 'Haslametrics',
  ncaa_net: 'NCAA NET',
  odds: 'Sportsbook Odds',
  action_splits: 'Public Betting Splits',
};

const KENPOM_DATASETS = [
  ['ratings', 'Ratings'],
  ['four_factors', 'Four Factors'],
  ['height_experience', 'Height/Exp'],
  ['home_court', 'HCA'],
  ['player_stats', 'Players'],
  ['ref_ratings', 'Refs'],
  ['fanmatch_games', 'FanMatch'],
];

const ModelLogicDialog = ({ open, onClose, dataHealth = [], onKenpomUploaded }) => {
  const dialogRef = useRef(null);
  const fileInputRef = useRef(null);
  const [selectedFile, setSelectedFile] = useState(null);
  const [pastedText, setPastedText] = useState('');
  const [kenpomStatus, setKenpomStatus] = useState(null);
  const [statusLoading, setStatusLoading] = useState(false);
  const [uploadState, setUploadState] = useState({ uploading: false, status: 'idle', message: '' });

  const bookmarkletCode = useMemo(() => {
    const origin = typeof window !== 'undefined' ? window.location.origin : '';
    return origin ? buildKenpomBookmarklet(origin) : '';
  }, []);

  const setBookmarkletEl = useCallback(
    (el) => {
      if (el && bookmarkletCode) {
        // Set href imperatively via callback ref without a JSX href prop so Chrome drag-to-bar always gets javascript:
        el.setAttribute('href', bookmarkletCode);
      }
    },
    [bookmarkletCode]
  );

  const handleCopyBookmarklet = async () => {
    if (!bookmarkletCode) return;
    try {
      await navigator.clipboard.writeText(bookmarkletCode);
      setUploadState({
        uploading: false,
        status: 'success',
        message: 'Bookmarklet URL copied. Save it as a Chrome bookmark URL, then click it while logged into kenpom.com.',
      });
    } catch {
      setUploadState({
        uploading: false,
        status: 'error',
        message: 'Could not access clipboard — drag the "Send KenPom to Basement Bets" button to your bookmarks bar instead.',
      });
    }
  };

  const handleBookmarkletClick = (e) => {
    e.preventDefault();
    handleCopyBookmarklet();
  };

  const fetchKenpomStatus = async () => {
    setStatusLoading(true);
    try {
      const res = await api.get('/api/admin/kenpom/status');
      setKenpomStatus(res.data || null);
    } catch {
      setKenpomStatus(null);
    } finally {
      setStatusLoading(false);
    }
  };

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open) {
      if (!dialog.open && typeof dialog.showModal === 'function') {
        dialog.showModal();
      }
      fetchKenpomStatus();
    } else if (dialog.open) {
      dialog.close();
    }
  }, [open]);

  const handleBackdropClick = (event) => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    const rect = dialog.getBoundingClientRect();
    const inside =
      rect.left <= event.clientX &&
      event.clientX <= rect.right &&
      rect.top <= event.clientY &&
      event.clientY <= rect.bottom;
    if (!inside) {
      onClose?.();
    }
  };

  const handleKenpomUpload = async (e) => {
    e.preventDefault();
    const trimmedPaste = pastedText.trim();
    if (!trimmedPaste && !selectedFile) {
      setUploadState({
        uploading: false,
        status: 'error',
        message: 'Paste the ratings table from kenpom.com OR choose a file first.',
      });
      return;
    }
    setUploadState({ uploading: true, status: 'uploading', message: '' });
    try {
      let res;
      if (trimmedPaste) {
        res = await api.post('/api/admin/kenpom/upload-csv', { csv_text: trimmedPaste });
      } else {
        const formData = new FormData();
        formData.append('file', selectedFile);
        res = await api.post('/api/admin/kenpom/upload-csv', formData);
      }
      const rowsCount = res?.data?.rows ?? 'all';
      const asof = res?.data?.asof_date ? ` · ${res.data.asof_date}` : '';
      const ds = res?.data?.datasets_synced || {};
      const extras = [
        ds.four_factors > 0 ? 'Four Factors' : null,
        ds.height_experience > 0 ? 'Height/Exp' : null,
        ds.home_court > 0 ? 'HCA' : null,
        ds.player_stats > 0 ? 'Players' : null,
        ds.ref_ratings > 0 ? 'Refs' : null,
        ds.fanmatch_games > 0 ? 'FanMatch' : null,
      ].filter(Boolean);
      const extraMsg = extras.length ? ` + ${extras.join(', ')}` : '';
      setUploadState({
        uploading: false,
        status: 'success',
        message: `Imported ${rowsCount} teams${extraMsg}${asof}. Updating today's predictions...`,
      });
      setSelectedFile(null);
      setPastedText('');
      if (fileInputRef.current) fileInputRef.current.value = '';
      await fetchKenpomStatus();
      onKenpomUploaded?.();
    } catch (err) {
      const detail = err?.response?.data?.detail || err?.message || 'Import failed';
      setUploadState({ uploading: false, status: 'error', message: String(detail) });
    }
  };

  const bySource = {};
  (dataHealth || []).forEach((item) => {
    if (item?.source) bySource[item.source] = item;
  });

  const kpActive = kenpomStatus ? Boolean(kenpomStatus.active) : String(bySource.kenpom?.status || '').toLowerCase() === 'ok';
  const kpDatasets = kenpomStatus?.datasets || {};

  return (
    <dialog
      ref={dialogRef}
      closedby="any"
      aria-labelledby="modelInfoDialogTitle"
      onCancel={(e) => {
        e.preventDefault();
        onClose?.();
      }}
      onClick={handleBackdropClick}
      className="today-modal w-[94dvw] max-w-2xl bg-slate-900 text-slate-100 border border-slate-700/80 rounded-2xl shadow-2xl p-0 overflow-hidden m-auto"
    >
      <div className="flex flex-col min-h-0 max-h-[90dvh]">
        <div className="flex items-center justify-between px-5 py-3.5 bg-slate-950/90 border-b border-slate-800 shrink-0">
          <div className="flex items-center gap-2.5">
            <div className="p-2 rounded-lg bg-blue-500/15 border border-blue-400/30 text-blue-400">
              <Info size={17} aria-hidden="true" />
            </div>
            <div>
              <h2 id="modelInfoDialogTitle" className="text-base font-bold text-white">
                Data &amp; Tools
              </h2>
              <p className="text-[11px] text-slate-400">
                Sync KenPom, check live feeds, and view scoring rules.
              </p>
            </div>
          </div>

          <form method="dialog">
            <button
              type="submit"
              onClick={onClose}
              aria-label="Close Data and Tools"
              className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-semibold border border-slate-700 cursor-pointer"
            >
              <X size={14} aria-hidden="true" />
              <span>Close</span>
            </button>
          </form>
        </div>

        <div className="p-5 overflow-y-auto space-y-4 text-xs leading-relaxed">
          {/* Section 1: KenPom Sync */}
          <section className={`rounded-xl border p-4 space-y-3 ${
            kpActive ? 'border-emerald-500/30 bg-emerald-950/15' : 'border-amber-500/40 bg-amber-950/15'
          }`}>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className={`font-bold uppercase tracking-wider ${kpActive ? 'text-emerald-300' : 'text-amber-300'}`}>
                KenPom Sync
              </h3>
              <span className={`px-2.5 py-0.5 rounded-full text-[11px] font-bold border ${
                kpActive
                  ? 'bg-emerald-500/15 border-emerald-500/35 text-emerald-200'
                  : 'bg-amber-500/15 border-amber-500/35 text-amber-200'
              }`}>
                {statusLoading ? 'Checking...' : kpActive ? 'Active · 2026-27' : 'Needs Update'}
              </span>
            </div>

            {kenpomStatus && (
              <div className="rounded-lg border border-slate-800 bg-slate-950/75 p-3 space-y-2">
                <p className="text-slate-200 font-medium">{kenpomStatus.human_summary}</p>
                <div className="flex flex-wrap gap-1.5 text-[10px]">
                  {KENPOM_DATASETS.map(([k, label]) => {
                    const count = Number(kpDatasets[k] || 0);
                    return (
                      <span
                        key={k}
                        className={`px-2 py-0.5 rounded border ${
                          count > 0
                            ? 'border-emerald-500/35 bg-emerald-500/10 text-emerald-200'
                            : 'border-slate-800 bg-slate-900/90 text-slate-400'
                        }`}
                      >
                        {label}: {count > 0 ? count : 'Off'}
                      </span>
                    );
                  })}
                </div>
              </div>
            )}

            {/* Single Primary Method: 1-Click Bookmark */}
            <div className="rounded-lg border border-indigo-500/35 bg-slate-950/65 p-3 space-y-2.5">
              <div className="font-semibold text-slate-100 flex items-center gap-1.5">
                <Bookmark size={13} className="text-indigo-300" aria-hidden="true" />
                <span>1-Click Bookmark</span>
              </div>
              <p id="kenpom-bookmarklet-hint" className="text-[11px] text-slate-300">
                Drag to your Bookmarks Bar once, open <strong>kenpom.com</strong> while logged in, then click it (~15s for all 7 tables).
              </p>
              <div className="flex flex-wrap items-center gap-2">
                <a
                  ref={setBookmarkletEl}
                  draggable
                  onClick={handleBookmarkletClick}
                  aria-describedby="kenpom-bookmarklet-hint"
                  className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white font-semibold text-xs cursor-grab active:cursor-grabbing"
                >
                  <Bookmark size={13} aria-hidden="true" />
                  <span>Send KenPom to Basement Bets</span>
                </a>
                <a
                  href="https://kenpom.com/"
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-100 font-semibold text-xs"
                >
                  <ExternalLink size={12} aria-hidden="true" />
                  <span>Open kenpom.com</span>
                </a>
                <button
                  type="button"
                  onClick={handleCopyBookmarklet}
                  className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-200 font-semibold text-xs cursor-pointer"
                >
                  <Copy size={12} aria-hidden="true" />
                  <span>Copy URL</span>
                </button>
              </div>
            </div>

            {/* Secondary Sync Options (collapsed via native details) */}
            <div className="space-y-2">
              <details className="group rounded-lg border border-slate-800 bg-slate-950/60">
                <summary className="list-none [&::-webkit-details-marker]:hidden flex items-center gap-1.5 px-3 py-2 text-[11px] font-semibold text-slate-300 hover:text-white cursor-pointer select-none">
                  <ChevronRight size={13} className="shrink-0 text-sky-400 transition-transform group-open:rotate-90" aria-hidden="true" />
                  <Clock size={12} className="shrink-0 text-sky-300" aria-hidden="true" />
                  <span>Auto-sync daily on your Mac (6:30 AM &amp; 11:30 AM)</span>
                </summary>
                <div className="px-3 pb-3 pt-1 space-y-2 border-t border-slate-800/70">
                  <p className="text-[11px] text-slate-400">
                    Runs automatically from your home IP via launchd. Run once in Terminal:
                  </p>
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-900 px-3 py-1.5">
                    <code className="text-[11px] text-sky-200 font-mono">bash scripts/install_mac_kenpom_sync.sh</code>
                    <button
                      type="button"
                      onClick={async () => {
                        try {
                          await navigator.clipboard.writeText('bash scripts/install_mac_kenpom_sync.sh');
                          setUploadState({
                            uploading: false,
                            status: 'success',
                            message: 'Install command copied. Run it once in Terminal inside your Basement Bets folder.',
                          });
                        } catch {
                          // ignore
                        }
                      }}
                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-200 text-[11px] font-semibold cursor-pointer"
                    >
                      <Copy size={11} aria-hidden="true" />
                      <span>Copy</span>
                    </button>
                  </div>
                </div>
              </details>

              <details className="group rounded-lg border border-slate-800 bg-slate-950/60">
                <summary className="list-none [&::-webkit-details-marker]:hidden flex items-center gap-1.5 px-3 py-2 text-[11px] font-semibold text-slate-300 hover:text-white cursor-pointer select-none">
                  <ChevronRight size={13} className="shrink-0 text-slate-400 transition-transform group-open:rotate-90" aria-hidden="true" />
                  <Upload size={12} className="shrink-0 text-slate-400" aria-hidden="true" />
                  <span>Manual paste / CSV or HTML upload</span>
                </summary>
                <form onSubmit={handleKenpomUpload} className="px-3 pb-3 pt-1.5 space-y-2.5 border-t border-slate-800/70">
                  <textarea
                    id="kenpom-paste-input"
                    aria-label="Paste KenPom ratings table"
                    rows={3}
                    value={pastedText}
                    onChange={(e) => setPastedText(e.target.value)}
                    placeholder={"Rk\tTeam\tConf\tW-L\tNetRtg\tORtg\tDRtg\tAdjT\n1\tDuke\tACC\t3-0\t+31.4\t124.2\t92.8\t68.9"}
                    className="w-full rounded-lg bg-slate-900 border border-slate-700 p-2 text-[11px] font-mono text-slate-100 placeholder:text-slate-600"
                  />
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <input
                      id="kenpom-csv-file"
                      aria-label="Upload KenPom CSV, TSV, or HTML file"
                      ref={fileInputRef}
                      type="file"
                      accept=".csv,.tsv,.txt,.html,.htm"
                      onChange={(e) => setSelectedFile(e.target.files?.[0] || null)}
                      className="text-xs text-slate-300 file:mr-2.5 file:py-1 file:px-2.5 file:rounded-lg file:border-0 file:bg-slate-800 file:text-slate-100 file:font-semibold hover:file:bg-slate-700"
                    />
                    <button
                      type="submit"
                      disabled={uploadState.uploading || (!pastedText.trim() && !selectedFile)}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white font-semibold text-xs cursor-pointer"
                    >
                      <Upload size={12} aria-hidden="true" />
                      <span>{uploadState.uploading ? 'Importing...' : 'Import'}</span>
                    </button>
                  </div>
                </form>
              </details>
            </div>

            <div aria-live="polite">
              {uploadState.message && (
                <div
                  className={`flex items-center gap-2 rounded-lg px-3 py-2 text-xs ${
                    uploadState.status === 'success'
                      ? 'bg-emerald-500/15 border border-emerald-500/30 text-emerald-200'
                      : 'bg-rose-500/15 border border-rose-500/30 text-rose-200'
                  }`}
                >
                  {uploadState.status === 'success' ? (
                    <CheckCircle2 size={14} aria-hidden="true" />
                  ) : (
                    <AlertCircle size={14} aria-hidden="true" />
                  )}
                  <span>{uploadState.message}</span>
                </div>
              )}
            </div>
          </section>

          {/* Section 2: Data Sources */}
          <section className="rounded-xl border border-slate-800 bg-slate-950/70 p-4 space-y-2.5">
            <h3 className="font-bold uppercase tracking-wider text-emerald-300">
              Data Sources
            </h3>
            <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
              {['torvik', 'kenpom', 'haslametrics', 'ncaa_net', 'odds', 'action_splits'].map((src) => {
                const row = bySource[src];
                const ok = String(row?.status || '').toLowerCase() === 'ok';
                const cnt = row?.last_row_count ?? row?.row_count;
                return (
                  <div key={src} className="rounded-lg border border-slate-800 bg-slate-900/90 px-3 py-2">
                    <div className="font-bold text-[11px] text-slate-300">{FEED_LABELS[src] || src}</div>
                    <div className={`mt-0.5 font-semibold ${ok ? 'text-emerald-300' : 'text-amber-300'}`}>
                      {ok ? 'Active' : src === 'kenpom' ? 'Needs Update' : 'Needs Refresh'}
                      {cnt != null ? ` (${cnt} rows)` : ''}
                    </div>
                  </div>
                );
              })}
            </div>
          </section>

          {/* Section 3: Model Guide (collapsed on demand) */}
          <details className="group rounded-xl border border-slate-800 bg-slate-950/70">
            <summary className="list-none [&::-webkit-details-marker]:hidden flex items-center gap-2 px-4 py-3 text-xs font-bold uppercase tracking-wider text-indigo-300 hover:text-indigo-200 cursor-pointer select-none">
              <ChevronRight size={14} className="shrink-0 text-indigo-400 transition-transform group-open:rotate-90" aria-hidden="true" />
              <span>How picks, confidence &amp; live trending work</span>
            </summary>
            <div className="px-4 pb-4 pt-1 space-y-3 border-t border-slate-800/70 text-[11px] text-slate-300">
              <p>
                <strong>Pick Blending &amp; Edge Bars:</strong> Blends <strong>BartTorvik</strong>, <strong>KenPom</strong>, and{' '}
                <strong>Haslametrics</strong> (up to 40%&ndash;60% rating weight when sources agree), adjusted for schedule strength,
                luck regression, recent form, rest/travel, and injuries. Bets require <strong>+2.0%+</strong> EV on Spreads,{' '}
                <strong>+3.5% Under / +4.1%+ Over</strong> on Totals, and <strong>+5.0% &amp; 52%+ win chance</strong> on Moneylines.
              </p>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                <div className="rounded-lg border border-emerald-500/30 bg-emerald-950/20 p-2.5">
                  <div className="font-bold text-emerald-300">HIGH (80&ndash;95)</div>
                  <div className="text-slate-300 mt-0.5">55.0%+ stress-tested win chance with positive value.</div>
                </div>
                <div className="rounded-lg border border-amber-500/30 bg-amber-950/20 p-2.5">
                  <div className="font-bold text-amber-300">MEDIUM (55&ndash;78)</div>
                  <div className="text-slate-300 mt-0.5">52.0%&ndash;54.9% win chance with positive value.</div>
                </div>
                <div className="rounded-lg border border-slate-700 bg-slate-900/80 p-2.5">
                  <div className="font-bold text-slate-300">LOW (15&ndash;49)</div>
                  <div className="text-slate-400 mt-0.5">Under 52.0% win chance &mdash; held back from top plays.</div>
                </div>
              </div>
              <p className="text-slate-400">
                <strong>Live Trending:</strong> Blends pre-game projection with live scoring pace (15% early up to 80% late).{' '}
                <span className="text-emerald-300 font-semibold">Green</span> = beating line by 1.25+ pts (spreads) / 1.5+ pts (totals);{' '}
                <span className="text-amber-300 font-semibold">Amber</span> = within margin;{' '}
                <span className="text-rose-300 font-semibold">Red</span> = missing by 1.25+ / 1.5+ pts.
              </p>
            </div>
          </details>
        </div>
      </div>
    </dialog>
  );
};

export default ModelLogicDialog;
