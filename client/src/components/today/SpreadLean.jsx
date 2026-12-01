import React, { useEffect, useState } from 'react';
import api from '../../api/axios';
import { fmtOdds, fmtSigned, fmtTimeEt } from './todayHelpers';

const pct = n => n == null ? '—' : (100 * n).toFixed(1) + '%';
const empty = { byGame: {}, status: 'Loading spread leans…' };

export function useSpreadLeans(day, refresh, edges) {
  const [state, setState] = useState(empty);
  useEffect(() => {
    if (!day) return;
    const controller = new AbortController();
    api.get('/api/ncaam/spread-leans', { params: { date: day }, signal: controller.signal })
      .then(({ data }) => {
        if (controller.signal.aborted) return;
        const byGame = {};
        for (const row of data) (byGame[row.event_id] ||= []).push(row);
        setState({ day, byGame, status: 'No verified pregame DK/FD spread pair' });
      }).catch(() => {
        if (!controller.signal.aborted) setState({ day, byGame: {}, status: 'Spread leans unavailable' });
      });
    return () => controller.abort();
  }, [day, refresh, edges]);
  return state.day === day ? state : empty;
}

export function SpreadLean({ game, rows, status }) {
  if (!rows?.length) return <div className="mt-2 text-xs text-slate-400">{status}</div>;
  const team = s => s.side === 'HOME' ? game.home_team : game.away_team;
  const preferred = (row, model) => {
    const total = row.sides.reduce((sum, s) => sum + (s[model] || 0), 0);
    return row.sides.find(s => total && s[model] / total > s.market + 1e-12);
  };
  return <div className="mt-2 space-y-2 text-xs">
    {rows.map(r => {
      const v = preferred(r, 'v3');
      const b = preferred(r, 'basement');
      const stale = Date.now() - new Date(r.quote_at).getTime() > 90 * 60000;
      return <details key={r.book}>
        <summary className="cursor-pointer text-sky-200">
          {r.book} · {v ? `v3 lean · ${team(v)} ${fmtSigned(v.line)} (${fmtOdds(v.price)})` : 'No v3 lean'}
          {v && <span className="block text-slate-300">{v.v3 > v.break_even ? 'Estimated value' : 'Lean only'} · Cover {pct(v.v3)} · needs {pct(v.break_even)}</span>}
          <span className="block text-slate-400">{game.final || Date.now() >= Date.parse(r.start_time) ? 'Pregame quote' : stale ? 'Stale quote' : 'Quote'} · {fmtTimeEt(r.quote_at)}</span>
        </summary>
        <p className="mt-1">Basement Line · {b ? team(b) + ' ' + fmtSigned(b.line) : r.sides[0].basement == null ? 'No verified pre-odds forecast' : 'No lean'}</p>
        {r.sides.map(s => {
          const margin = r.final && r.home_score != null && r.away_score != null
            ? (r.home_score - r.away_score) * (s.side === 'HOME' ? 1 : -1) + s.line : null;
          return <div key={s.side} className="mt-1 text-slate-300">
            <strong>{team(s)} {fmtSigned(s.line)} ({fmtOdds(s.price)})</strong>
            <div>v3 {pct(s.v3)} · Basement {pct(s.basement)} · break-even {pct(s.break_even)}</div>
            {margin != null && <div>{margin > 0 ? 'Covered' : margin < 0 ? 'Lost' : 'Push'}</div>}
          </div>;
        })}
      </details>;
    })}
  </div>;
}
