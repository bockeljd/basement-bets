"""Pre-game injury & availability service for NCAAM.

Combines:
1. Live Rotowire College Basketball injury JSON feed (team, player, position, injury, status).
2. Stored DB rows from `action_injuries` (populated by ingest_enrichment_live.py from Rotowire + ESPN).

Provides conservative uncertainty multipliers (sigma inflation) and structured
plain-English injury summaries for the model and UI without blocking on missing feeds.
"""

from __future__ import annotations

import hashlib
import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

import requests

from src.database import _exec, get_admin_db_connection, get_db_connection, get_latest_action_injuries
from src.utils.naming import standardize_team_name
from src.utils.team_matcher import TeamMatcher


ROTOWIRE_INJURY_URL = "https://www.rotowire.com/cbasketball/tables/injury-report.php?team=ALL&pos=ALL"

ROTOWIRE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.rotowire.com/cbasketball/injury-report.php",
    "Accept": "application/json, text/plain, */*",
}


def _safe_num(val: Any) -> Optional[float]:
    """Safely coerce numeric player metrics to float, returning None if missing."""
    if val is None or val == "":
        return None
    try:
        num = float(val)
        return num if num == num else None
    except Exception:
        return None


def _is_long_term_priced_in(status: Optional[str], desc: Optional[str] = None) -> bool:
    """Return True for season-long, redshirt, or long-term absences already priced into market odds."""
    text = f"{status or ''} {desc or ''}".strip().lower()
    if not text:
        return False
    return any(
        tok in text
        for tok in (
            "redshirt",
            "medical redshirt",
            "out for season",
            "out for the season",
            "for season",
            "season-ending",
            "season ending",
            "academically ineligible",
        )
    )


def _freshness_scale(reported_at: Any, now_utc: datetime) -> float:
    """Dampen older injury reports (>72h) that sportsbooks have already absorbed into market lines."""
    if not reported_at:
        return 1.0
    parsed: Optional[datetime] = None
    if isinstance(reported_at, datetime):
        parsed = reported_at
    elif isinstance(reported_at, str):
        raw = reported_at.strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError:
            return 1.0
    if parsed is None:
        return 1.0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    age_seconds = (now_utc - parsed.astimezone(timezone.utc)).total_seconds()
    return 0.35 if age_seconds > 72.0 * 3600.0 else 1.0


def classify_injury_severity(status: Optional[str]) -> str:
    """Classify injury status string into OUT, DOUBTFUL, QUESTIONABLE, or INFO."""
    s = str(status or "").strip().lower()
    if any(tok in s for tok in ("out", "suspended", "redshirt", "season", "inactive")):
        return "OUT"
    if "doubtful" in s:
        return "DOUBTFUL"
    if any(tok in s for tok in ("questionable", "gtd", "game time", "day-to-day", "probable")):
        return "QUESTIONABLE"
    return "INFO"


def _team_names_match(matcher: TeamMatcher, candidate: str, canonical: str) -> bool:
    if not candidate or not canonical:
        return False
    c_std = matcher.normalize(standardize_team_name(candidate))
    t_std = matcher.normalize(standardize_team_name(canonical))
    if not c_std or not t_std:
        return False
    if c_std == t_std:
        return True
    c_tokens = c_std.split()
    t_tokens = t_std.split()
    if len(c_tokens) <= len(t_tokens) and t_tokens[: len(c_tokens)] == c_tokens:
        if len(t_tokens) > len(c_tokens) and t_tokens[len(c_tokens)] in TeamMatcher._DISAMBIGUATING_NEXT_WORDS:
            return False
        return True
    if len(t_tokens) <= len(c_tokens) and c_tokens[: len(t_tokens)] == t_tokens:
        if len(c_tokens) > len(t_tokens) and c_tokens[len(t_tokens)] in TeamMatcher._DISAMBIGUATING_NEXT_WORDS:
            return False
        return True
    return False


class InjuryService:
    """Fetch, persist, and evaluate pre-game college basketball injuries."""

    def __init__(self) -> None:
        self.matcher = TeamMatcher()
        self._live_feed_cache: Optional[List[Dict[str, Any]]] = None

    def fetch_rotowire_injuries(self, timeout: int = 12) -> List[Dict[str, Any]]:
        """Fetch live Rotowire NCAAM injury table JSON."""
        if os.environ.get("BASEMENT_SKIP_NEWS") == "1" or os.environ.get("BACKTEST_NO_NETWORK") == "1":
            return []
        try:
            resp = requests.get(ROTOWIRE_INJURY_URL, headers=ROTOWIRE_HEADERS, timeout=timeout)
            resp.raise_for_status()
            rows = resp.json()
            if not isinstance(rows, list):
                return []
            cleaned = []
            for r in rows:
                if not isinstance(r, dict):
                    continue
                player = (r.get("player") or "").strip()
                team = (r.get("team") or "").strip()
                if not player or not team:
                    continue
                cleaned.append(
                    {
                        "player": player,
                        "team": team,
                        "position": (r.get("position") or "").strip(),
                        "injury": (r.get("injury") or "").strip(),
                        "status": (r.get("status") or "").strip(),
                        "severity": classify_injury_severity(r.get("status")),
                        "source": "Rotowire",
                    }
                )
            return cleaned
        except Exception as e:
            print(f"[Injuries] Rotowire fetch failed: {e}")
            return []

    def sync_injuries_for_dates(
        self,
        dates_iso: Optional[List[str]] = None,
        extra_espn_injuries: Optional[List[Dict[str, Any]]] = None,
    ) -> int:
        """Persist Rotowire + optional ESPN injuries into `action_injuries` linked to DB events."""
        if not dates_iso:
            now_et = datetime.now(ZoneInfo("America/New_York"))
            dates_iso = [
                now_et.strftime("%Y-%m-%d"),
                (now_et + timedelta(days=1)).strftime("%Y-%m-%d"),
            ]

        rotowire_rows = self.fetch_rotowire_injuries()
        events = []
        with get_db_connection() as conn:
            ev_rows = _exec(
                conn,
                """
                SELECT id, home_team, away_team
                FROM events
                WHERE league = 'NCAAM'
                  AND DATE(start_time AT TIME ZONE 'America/New_York')::text = ANY(%s)
                """,
                (dates_iso,),
            ).fetchall()
            events = [dict(r) for r in ev_rows] if ev_rows else []

        if not events:
            return 0

        to_insert: List[Dict[str, Any]] = []
        for inj in rotowire_rows:
            t_name = inj["team"]
            for ev in events:
                matched_side_team = None
                if _team_names_match(self.matcher, t_name, ev["home_team"]):
                    matched_side_team = ev["home_team"]
                elif _team_names_match(self.matcher, t_name, ev["away_team"]):
                    matched_side_team = ev["away_team"]
                if matched_side_team:
                    to_insert.append(
                        {
                            "event_id": ev["id"],
                            "team_id": matched_side_team,
                            "player_name": inj["player"],
                            "status": inj["status"],
                            "description": f"{inj['position']} — {inj['injury']} ({inj['source']})".strip(" —"),
                            "source_url": ROTOWIRE_INJURY_URL,
                        }
                    )

        for espn_item in extra_espn_injuries or []:
            for eid in espn_item.get("db_event_ids") or []:
                to_insert.append(
                    {
                        "event_id": eid,
                        "team_id": espn_item.get("team"),
                        "player_name": espn_item.get("player"),
                        "status": espn_item.get("status"),
                        "description": f"{espn_item.get('position', '')} — {espn_item.get('injury', '')} (ESPN)".strip(" —"),
                        "source_url": "https://site.api.espn.com/",
                    }
                )

        if not to_insert:
            return 0

        saved = 0
        day_bucket = datetime.now(timezone.utc).strftime("%Y%m%d")
        sql = """
        INSERT INTO action_injuries(id, event_id, team_id, player_name, status, description, reported_at, source_url, fingerprint)
        VALUES (%s, %s, %s, %s, %s, %s, NOW(), %s, %s)
        ON CONFLICT (fingerprint) DO UPDATE SET
            status = EXCLUDED.status,
            description = EXCLUDED.description,
            reported_at = NOW();
        """
        with get_admin_db_connection() as conn:
            for item in to_insert:
                fp_raw = f"{item['event_id']}:{item.get('team_id')}:{item['player_name']}:{day_bucket}"
                fp = hashlib.md5(fp_raw.encode("utf-8")).hexdigest()
                _exec(
                    conn,
                    sql,
                    (
                        str(uuid.uuid4()),
                        item["event_id"],
                        item.get("team_id"),
                        item["player_name"],
                        item.get("status"),
                        item.get("description"),
                        item.get("source_url"),
                        fp,
                    ),
                )
                saved += 1
            conn.commit()
        return saved

    @staticmethod
    def _norm_player(name: Any) -> str:
        """Normalize a player name for tolerant roster matching."""
        return re.sub(r"[^a-z0-9]+", "", str(name or "").lower())

    @staticmethod
    def _parse_player_tokens(name: Any) -> tuple[str, str, str]:
        """Parse 'First Last' or 'Last, First' (stripping Jr./Sr./II/III/IV/V) -> (first, last, full)."""
        raw = str(name or "").strip()
        if not raw:
            return ("", "", "")
        if "," in raw:
            parts = [p.strip() for p in raw.split(",") if p.strip()]
            if len(parts) >= 2:
                suffixes_raw = {"jr", "jr.", "sr", "sr.", "ii", "iii", "iv", "v"}
                if parts[1].lower() in suffixes_raw and len(parts) == 2:
                    raw = parts[0]
                else:
                    raw = " ".join(parts[1:] + [parts[0]])
        words = [re.sub(r"[^a-z0-9]", "", w.lower()) for w in raw.split()]
        words = [w for w in words if w]
        while len(words) >= 2 and words[-1] in {"jr", "sr", "ii", "iii", "iv", "v"}:
            words.pop()
        if not words:
            return ("", "", "")
        first = words[0]
        last = words[-1] if len(words) > 1 else words[0]
        return (first, last, "".join(words))

    @staticmethod
    def _match_roster_player(
        player_name: Any,
        kp_players: Optional[List[Dict[str, Any]]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Tolerantly match an injured player name against a team's roster stats list."""
        if not kp_players:
            return None
        target_first, target_last, target_full = InjuryService._parse_player_tokens(player_name)
        if not target_full:
            return None

        parsed_rows: List[tuple[str, str, str, Dict[str, Any]]] = []
        for row in kp_players:
            if not isinstance(row, dict):
                continue
            cand_name = row.get("player_name") or row.get("name") or ""
            c_first, c_last, c_full = InjuryService._parse_player_tokens(cand_name)
            if not c_full:
                continue
            m = row.get("metrics") if isinstance(row.get("metrics"), dict) else row
            if not isinstance(m, dict):
                continue
            parsed_rows.append((c_first, c_last, c_full, m))

        if not parsed_rows:
            return None

        # 1. Exact suffix-stripped full match
        for _, _, c_full, m in parsed_rows:
            if c_full == target_full:
                return m

        # 2. Substring full match for distinct multi-char names
        if len(target_full) >= 5:
            for _, _, c_full, m in parsed_rows:
                if target_full in c_full or c_full in target_full:
                    return m

        # 3 & 4. Last-name disambiguation: unique prefix first match, then unique initial match
        if target_first and len(target_last) >= 3:
            prefix_hits = []
            initial_hits = []
            for c_first, c_last, _, m in parsed_rows:
                if c_last != target_last or not c_first:
                    continue
                if min(len(target_first), len(c_first)) >= 3 and (
                    c_first.startswith(target_first) or target_first.startswith(c_first)
                ):
                    prefix_hits.append(m)
                elif c_first[0] == target_first[0]:
                    initial_hits.append(m)
            if len(prefix_hits) == 1:
                return prefix_hits[0]
            if not prefix_hits and len(initial_hits) == 1:
                return initial_hits[0]

        return None

    @staticmethod
    def _estimate_player_point_impact_details(
        player_name: Any,
        kp_players: Optional[List[Dict[str, Any]]] = None,
        desc: str = "",
    ) -> tuple[float, Dict[str, Any]]:
        """
        Estimate single-player point value above bench replacement for NCAAM plus metadata.

        Combines minutes share, usage, offensive rating, PORPAG, and two-way BPM when
        available so both high-usage scorers and low-usage defensive anchors are valued.
        """
        matched_metrics = InjuryService._match_roster_player(player_name, kp_players)

        if matched_metrics:
            raw_min_pct = _safe_num(matched_metrics.get("min_pct"))
            raw_alt_min = _safe_num(
                matched_metrics.get("min")
                or matched_metrics.get("mpg")
                or matched_metrics.get("minutes")
            )
            min_share = raw_min_pct
            if min_share is None and raw_alt_min is not None:
                min_share = min(100.0, (raw_alt_min / 40.0) * 100.0) if raw_alt_min <= 40.0 else raw_alt_min

            usg = _safe_num(matched_metrics.get("usg") or matched_metrics.get("usage") or matched_metrics.get("usg_pct"))
            ppg = _safe_num(matched_metrics.get("ppg") or matched_metrics.get("pts"))
            ortg = _safe_num(matched_metrics.get("ortg"))
            porpag = _safe_num(matched_metrics.get("porpag"))
            bpm = _safe_num(matched_metrics.get("bpm"))

            meta = {
                "min_pct": round(min_share, 1) if min_share is not None else None,
                "usg": round(usg, 1) if usg is not None else None,
                "ortg": round(ortg, 1) if ortg is not None else None,
                "porpag": round(porpag, 2) if porpag is not None else None,
                "bpm": round(bpm, 2) if bpm is not None else None,
            }

            if min_share is not None:
                # Deep-bench walk-on guard: low-minute players stay at replacement impact
                if min_share < 18.0 and (porpag is None or porpag < 0.8):
                    return 0.15, meta

                min_frac = min(1.0, max(0.0, min_share / 100.0))
                usage_base = max(0.0, (min_share - 18.0) / 30.0) * 1.12
                if usg is not None:
                    if usg > 18.0:
                        usage_base *= 1.0 + min(0.8, (usg - 18.0) / 20.0)
                    elif usg < 14.0:
                        usage_base *= 0.88
                if ortg is not None:
                    if ortg >= 112.0:
                        usage_base *= 1.10
                    elif ortg <= 95.0:
                        usage_base *= 0.85

                bpm_pts = max(0.0, (bpm + 2.0) * min_frac * 0.68 * 0.55) if bpm is not None else None
                porpag_pts = max(0.0, porpag * 0.58) if porpag is not None else None
                if bpm_pts is not None and porpag_pts is not None:
                    two_way = 0.55 * bpm_pts + 0.45 * porpag_pts
                elif bpm_pts is not None:
                    two_way = bpm_pts
                elif porpag_pts is not None:
                    two_way = porpag_pts
                else:
                    two_way = None

                if two_way is not None:
                    base = max(two_way * 0.85, 0.65 * two_way + 0.35 * usage_base)
                else:
                    base = usage_base

                return round(max(0.15, min(3.0, base)), 2), meta

            if ppg is not None:
                base = max(0.25, (ppg - 3.0) * 0.16)
                return round(max(0.15, min(3.0, base)), 2), meta

        desc_low = str(desc or "").lower()
        if any(tok in desc_low for tok in ("star", "leading", "starter", "pg", "point guard")):
            return 1.1, {}
        if any(tok in desc_low for tok in ("redshirt", "walk-on", "reserve")):
            return 0.15, {}
        return 0.65, {}

    @staticmethod
    def _estimate_player_point_impact(
        player_name: Any,
        kp_players: Optional[List[Dict[str, Any]]] = None,
        desc: str = "",
    ) -> float:
        """
        Estimate single-player point value above bench replacement for NCAAM.
        """
        pts, _ = InjuryService._estimate_player_point_impact_details(
            player_name, kp_players=kp_players, desc=desc
        )
        return pts

    def evaluate_injuries(
        self,
        injuries: List[Dict[str, Any]],
        home_team: str,
        away_team: str,
        home_players: Optional[List[Dict[str, Any]]] = None,
        away_players: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """Compute uncertainty multiplier, spread/total point impact, and UI summary."""
        home_out = 0
        away_out = 0
        gtd_count = 0
        priced_in_count = 0
        home_impact_pts = 0.0
        away_impact_pts = 0.0
        impact_players: List[Dict[str, Any]] = []
        cleaned: List[Dict[str, Any]] = []
        now_utc = datetime.now(timezone.utc)

        # Stored reports are newest first. A later status replaces the earlier
        # report for that player before counts, uncertainty, or points are updated.
        seen_players = set()
        for item in injuries or []:
            player = item.get("player_name") or item.get("player")
            status = item.get("status") or "Questionable"
            team_ref = item.get("team_id") or item.get("team") or ""
            desc = item.get("description") or item.get("injury") or ""
            sev = classify_injury_severity(status)
            priced_in = _is_long_term_priced_in(status, desc)

            side = None
            if _team_names_match(self.matcher, team_ref, home_team):
                side = "home"
            elif _team_names_match(self.matcher, team_ref, away_team):
                side = "away"

            player_key = self._norm_player(player)
            identity = (side or team_ref, player_key)
            if player_key:
                if identity in seen_players:
                    continue
                seen_players.add(identity)

            sev_weight = 0.0
            if priced_in:
                priced_in_count += 1
            elif sev == "OUT":
                sev_weight = 1.0
                if side == "home":
                    home_out += 1
                elif side == "away":
                    away_out += 1
            elif sev == "DOUBTFUL":
                sev_weight = 0.75
                if side == "home":
                    home_out += 1
                elif side == "away":
                    away_out += 1
            elif sev == "QUESTIONABLE":
                sev_weight = 0.25
                gtd_count += 1

            fresh_scale = _freshness_scale(item.get("reported_at"), now_utc)
            est_pts = 0.0
            if sev_weight > 0 and side in ("home", "away"):
                roster = home_players if side == "home" else away_players
                raw_pts, player_meta = self._estimate_player_point_impact_details(
                    player, roster, desc=desc
                )
                est_pts = round(raw_pts * sev_weight * fresh_scale, 2)
                if side == "home":
                    home_impact_pts += est_pts
                else:
                    away_impact_pts += est_pts
                if est_pts >= 0.25:
                    entry: Dict[str, Any] = {
                        "player": player,
                        "side": side,
                        "status": status,
                        "severity": sev,
                        "est_pts": est_pts,
                    }
                    for mk in ("min_pct", "usg", "ortg", "porpag", "bpm"):
                        if player_meta.get(mk) is not None:
                            entry[mk] = player_meta[mk]
                    impact_players.append(entry)

            cleaned.append(
                {
                    "player": player,
                    "team": team_ref,
                    "side": side,
                    "status": status,
                    "severity": sev,
                    "detail": desc,
                    "est_pts": est_pts if est_pts > 0 else None,
                    **({"priced_in": True} if priced_in else {}),
                }
            )

        home_impact_pts = round(min(4.5, home_impact_pts), 2)
        away_impact_pts = round(min(4.5, away_impact_pts), 2)
        # Home spread sign convention: negative = home favored. Missing home points push spread +; away points push -.
        spread_adj = round(max(-3.0, min(3.0, home_impact_pts - away_impact_pts)), 2)
        # Missing primary scorers slightly depress scoring expectation (bounded; bench still fills possessions).
        total_adj = round(max(-3.0, min(0.0, -0.35 * (home_impact_pts + away_impact_pts))), 2)

        # Conservative uncertainty inflation when active players are Out/Doubtful/GTD
        out_total = home_out + away_out
        sigma_mult = 1.0
        if out_total >= 2:
            sigma_mult = 1.07
        elif out_total == 1:
            sigma_mult = 1.04
        elif gtd_count >= 1:
            sigma_mult = 1.02

        return {
            "has_injuries": bool(cleaned),
            "injuries": cleaned,
            "home_out_count": home_out,
            "away_out_count": away_out,
            "gtd_count": gtd_count,
            "priced_in_count": priced_in_count,
            "sigma_mult": sigma_mult,
            "home_impact_pts": home_impact_pts,
            "away_impact_pts": away_impact_pts,
            "spread_adj": spread_adj,
            "total_adj": total_adj,
            "impact_players": impact_players,
        }

    def get_matchup_injuries(
        self,
        event_id: str,
        home_team: str,
        away_team: str,
        allow_live_fallback: bool = False,
        home_players: Optional[List[Dict[str, Any]]] = None,
        away_players: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """Load injuries for an event from DB `action_injuries`, with optional Rotowire fallback."""
        rows = []
        if os.environ.get("REQUIRE_DATABASE") != "0":
            rows = get_latest_action_injuries(event_id)

        if not rows and allow_live_fallback:
            if self._live_feed_cache is None:
                self._live_feed_cache = self.fetch_rotowire_injuries()
            for inj in self._live_feed_cache or []:
                if _team_names_match(self.matcher, inj["team"], home_team) or _team_names_match(
                    self.matcher, inj["team"], away_team
                ):
                    rows.append(inj)

        return self.evaluate_injuries(
            rows,
            home_team=home_team,
            away_team=away_team,
            home_players=home_players,
            away_players=away_players,
        )
