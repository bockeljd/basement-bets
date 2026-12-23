"""NCAA NET rankings client (source: NCAA.com).

We use the NCAA.com NET rankings page as the canonical source for:
- NET rank
- Overall record
- Location splits (road/neutral/home)
- Quadrant records (Q1-Q4)

This is intended for UI context in the Research → Details modal.

Note: NCAA.com markup can change. Parser is defensive and stores raw row text.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import os
import time
from typing import Any
from zoneinfo import ZoneInfo

import re
import requests


NET_URL = "https://www.ncaa.com/rankings/basketball-men/d1/ncaa-mens-basketball-net-rankings"

_SNAPSHOT_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_CACHE_TTL_SECONDS = 300.0

_NET_ALIASES: dict[str, list[str]] = {
    "uconn": ["connecticut", "uconn huskies"],
    "connecticut": ["uconn"],
    "ole miss": ["mississippi", "ole miss rebels"],
    "mississippi": ["ole miss"],
    "nc state": ["north carolina state", "nc state wolfpack"],
    "north carolina state": ["nc state"],
    "fla atlantic": ["florida atlantic", "fau"],
    "florida atlantic": ["fla atlantic", "fau"],
    "app state": ["appalachian state"],
    "appalachian state": ["app state"],
    "miami fl": ["miami florida", "miami hurricanes", "miami"],
    "miami oh": ["miami ohio", "miami redhawks"],
    "penn": ["pennsylvania", "pennsylvania quakers"],
    "pennsylvania": ["penn", "penn quakers"],
    "saint johns ny": ["saint johns", "st johns", "saint johns red storm"],
    "saint marys ca": ["saint marys", "st marys", "saint marys gaels"],
    "lmu ca": ["loyola marymount", "lmu"],
    "loyola marymount": ["lmu ca", "lmu"],
    "loyola chicago": ["loyola il", "loyola ramblers"],
    "san jose state": ["san jose st", "sjsu"],
    "utsa": ["ut san antonio", "texas san antonio"],
    "utep": ["texas el paso"],
    "vcu": ["virginia commonwealth"],
    "smu": ["southern methodist"],
    "tcu": ["texas christian"],
    "lsu": ["louisiana state"],
    "byu": ["brigham young"],
    "ucf": ["central florida"],
    "usc": ["southern california"],
    "unlv": ["nevada las vegas"],
    "fgcu": ["florida gulf coast"],
    "uncw": ["unc wilmington"],
    "charleston": ["college of charleston", "col of charleston"],
    "col of charleston": ["charleston", "college of charleston"],
    "grambling": ["grambling state"],
    "grambling state": ["grambling"],
    "nicholls": ["nicholls state"],
    "nicholls state": ["nicholls"],
    "mcneese": ["mcneese state"],
    "mcneese state": ["mcneese"],
    "alabama a m": ["alabama a&m", "alabama am"],
    "florida a m": ["florida a&m", "florida am"],
    "texas a m": ["texas a&m", "texas am"],
    "north carolina a t": ["nc a t", "n c a t", "north carolina at"],
    "ut martin": ["tennessee martin"],
    "ualr": ["little rock", "arkansas little rock"],
    "little rock": ["ualr", "arkansas little rock"],
    "siue": ["siu edwardsville"],
    "siu edwardsville": ["siue"],
    "umass": ["massachusetts"],
    "umbc": ["maryland baltimore county"],
    "umkc": ["kansas city", "missouri kansas city"],
    "unco": ["northern colorado"],
    "usc upstate": ["south carolina upstate"],
    "se louisiana": ["southeastern louisiana"],
    "southeastern la": ["southeastern louisiana", "se louisiana"],
    "cal baptist": ["california baptist"],
    "california baptist": ["cal baptist"],
    "sam houston": ["sam houston state"],
    "sam houston state": ["sam houston"],
    "se missouri state": ["southeast missouri state", "semo"],
    "central conn state": ["central connecticut", "central connecticut state", "ccsu"],
    "fdu": ["fairleigh dickinson"],
    "fairleigh dickinson": ["fdu"],
    "prairie view": ["prairie view a m", "prairie view am"],
    "southern u": ["southern university", "southern jaguars"],
    "tarleton state": ["tarleton", "tarleton st"],
    "texas a m corpus christi": ["texas am corpus christi", "tamucc"],
    "ut rio grande valley": ["utrgv"],
    "queens nc": ["queens", "queens university"],
    "west ga": ["west georgia"],
    "east texas a m": ["texas a m commerce", "east texas am"],
}

_QUALIFYING_TOKENS = {
    "state",
    "tech",
    "central",
    "southern",
    "northern",
    "eastern",
    "western",
    "northeastern",
    "northwestern",
    "southeastern",
    "southwestern",
    "coastal",
    "international",
    "christian",
    "poly",
    "oh",
    "fl",
    "ca",
    "ny",
    "pa",
    "nc",
    "sc",
    "tx",
    "il",
    "a",
    "m",
    "t",
    "am",
    "at",
    "baptist",
    "atlantic",
    "gulf",
    "valley",
}


def parse_through_games_date(through_games: str | None) -> str:
    """Parse NCAA banner e.g. 'Through Games Dec. 06 2026' -> 'YYYY-MM-DD'."""
    if through_games:
        m = re.search(
            r"Through Games\s+([A-Za-z]{3,}\.?)\s+(\d{1,2}),?\s+(\d{4})",
            str(through_games),
            re.IGNORECASE,
        )
        if m:
            mon_raw = m.group(1).replace(".", "").strip()
            for fmt in ("%b %d %Y", "%B %d %Y"):
                try:
                    dt = datetime.strptime(f"{mon_raw} {m.group(2)} {m.group(3)}", fmt)
                    return dt.strftime("%Y-%m-%d")
                except Exception:
                    continue
    return datetime.now(ZoneInfo("America/New_York")).strftime("%Y-%m-%d")


def parse_wl(record_str: str | None) -> tuple[int, int] | None:
    """Parse 'W-L' text like '3-1' into integer tuple (wins, losses)."""
    if not record_str:
        return None
    m = re.match(r"^\s*(\d+)\s*[-–]\s*(\d+)\s*$", str(record_str))
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


def compute_game_quadrant(opp_net_rank: int | None, location: str) -> str | None:
    """Compute official NCAA NET Quadrant ('Q1'..'Q4') given opponent NET rank and game location."""
    if opp_net_rank is None:
        return None
    try:
        rk = int(opp_net_rank)
    except Exception:
        return None
    if rk <= 0:
        return None
    loc = str(location or "").strip().lower()
    if loc == "home":
        if rk <= 30:
            return "Q1"
        if rk <= 75:
            return "Q2"
        if rk <= 160:
            return "Q3"
        return "Q4"
    if loc == "neutral":
        if rk <= 50:
            return "Q1"
        if rk <= 100:
            return "Q2"
        if rk <= 200:
            return "Q3"
        return "Q4"
    if loc in ("away", "road"):
        if rk <= 75:
            return "Q1"
        if rk <= 135:
            return "Q2"
        if rk <= 240:
            return "Q3"
        return "Q4"
    return None


def _normalize_net_name(name: str | None) -> str:
    s = str(name or "").lower().strip()
    if not s:
        return ""
    s = s.replace("&", " ")
    s = re.sub(r"['’`]", "", s)
    s = re.sub(r"[().,]", " ", s)
    s = re.sub(r"\s*[-/]\s*", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    tokens = s.split()
    out: list[str] = []
    for idx, tok in enumerate(tokens):
        if tok == "st":
            # Leading St. or Mount St. / Mt. St. is 'saint'; trailing 'St.' is 'state'.
            if idx == 0 or (idx >= 1 and out[-1] in ("mount", "mt")):
                out.append("saint")
            else:
                out.append("state")
        elif tok == "mt":
            out.append("mount")
        elif tok == "n":
            out.append("north")
        elif tok == "s":
            out.append("south")
        elif tok == "e":
            out.append("east")
        elif tok == "w":
            out.append("west")
        else:
            out.append(tok)
    return " ".join(out)


@dataclass
class NetRow:
    rank: int | None
    school: str
    record: str | None = None
    conf: str | None = None
    road: str | None = None
    neutral: str | None = None
    home: str | None = None
    prev: int | None = None
    quad1: str | None = None
    quad2: str | None = None
    quad3: str | None = None
    quad4: str | None = None
    raw: str | None = None


class NcaamNetClient:
    def fetch(self) -> dict[str, Any]:
        headers = {
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }
        r = requests.get(NET_URL, headers=headers, timeout=(10, 15))
        r.raise_for_status()
        return {
            "fetched_at": datetime.utcnow().isoformat() + "Z",
            "html": r.text,
        }

    def parse(self, html: str) -> tuple[str | None, list[NetRow]]:
        """Parse NET table from NCAA.com HTML.

        Returns:
          - through_games (e.g. "Through Games Feb. 13 2026") if found
          - list of rows
        """
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html or "", "html.parser")

        # Attempt to find "Through Games" banner
        through_games = None
        try:
            txt = soup.get_text(" ", strip=True)
            m = re.search(r"Through Games\s+([A-Za-z]{3,}\.?)\s+(\d{1,2})\s+(\d{4})", txt)
            if m:
                through_games = f"Through Games {m.group(1)} {m.group(2)} {m.group(3)}"
        except Exception:
            through_games = None

        # Find a table that includes headers 'Rank' and 'School'
        table = None
        for t in soup.find_all("table"):
            h = t.get_text(" ", strip=True)
            if "Rank" in h and "School" in h and "Quad 1" in h:
                table = t
                break

        if table is None:
            # Fallback: extract from readability-like plain text blocks
            text = soup.get_text("\n", strip=True)
            return through_games, self._parse_text_fallback(text)

        rows: list[NetRow] = []
        for tr in table.find_all("tr"):
            cells = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
            if not cells:
                continue
            # Skip header rows
            if any(x.lower() == "rank" for x in cells[:2]):
                continue

            # Expected order:
            # Rank, School, Record, Conf, Road, Neutral, Home, Non-Div I, Prev, Quad 1..4
            # But NCAA occasionally varies. We'll map by position with guards.
            try:
                rank = int(re.sub(r"[^0-9]", "", cells[0]) or "")
            except Exception:
                rank = None

            school = cells[1] if len(cells) > 1 else ""
            if not school:
                continue

            def g(i):
                return cells[i] if len(cells) > i and cells[i] not in ("—", "-") else None

            # Some tables include Non-Div I column before Prev.
            record = g(2)
            conf = g(3)
            road = g(4)
            neutral = g(5)
            home = g(6)
            prev = None
            # prev is usually at 9, but may be at 8 depending on whether Non-Div I exists.
            prev_candidate = g(8) or g(9)
            try:
                prev = int(prev_candidate) if prev_candidate is not None else None
            except Exception:
                prev = None

            # Quads: last 4 columns
            quad1 = cells[-4] if len(cells) >= 4 else None
            quad2 = cells[-3] if len(cells) >= 3 else None
            quad3 = cells[-2] if len(cells) >= 2 else None
            quad4 = cells[-1] if len(cells) >= 1 else None

            rows.append(
                NetRow(
                    rank=rank,
                    school=school,
                    record=record,
                    conf=conf,
                    road=road,
                    neutral=neutral,
                    home=home,
                    prev=prev,
                    quad1=quad1,
                    quad2=quad2,
                    quad3=quad3,
                    quad4=quad4,
                    raw=" | ".join(cells),
                )
            )

        return through_games, rows

    def _parse_text_fallback(self, text: str) -> list[NetRow]:
        """Very defensive fallback parser from plain text.

        This is less reliable but better than nothing if NCAA changes markup.
        """
        lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
        # Find header line index
        try:
            hdr = lines.index("Rank")
        except Exception:
            hdr = 0
        # After header, rows tend to be blocks of 1 rank + 12 columns.
        # We'll greedily scan for rank lines.
        rows: list[NetRow] = []
        i = 0
        while i < len(lines):
            if re.fullmatch(r"\d{1,3}", lines[i]):
                try:
                    rank = int(lines[i])
                    school = lines[i + 1]
                    record = lines[i + 2] if i + 2 < len(lines) else None
                    conf = lines[i + 3] if i + 3 < len(lines) else None
                    road = lines[i + 4] if i + 4 < len(lines) else None
                    neutral = lines[i + 5] if i + 5 < len(lines) else None
                    home = lines[i + 6] if i + 6 < len(lines) else None
                    prev = None
                    try:
                        prev = int(lines[i + 8])
                    except Exception:
                        prev = None
                    quad1 = lines[i + 9] if i + 9 < len(lines) else None
                    quad2 = lines[i + 10] if i + 10 < len(lines) else None
                    quad3 = lines[i + 11] if i + 11 < len(lines) else None
                    quad4 = lines[i + 12] if i + 12 < len(lines) else None
                    rows.append(NetRow(rank=rank, school=school, record=record, conf=conf, road=road, neutral=neutral, home=home, prev=prev, quad1=quad1, quad2=quad2, quad3=quad3, quad4=quad4, raw=None))
                    i += 13
                    continue
                except Exception:
                    pass
            i += 1
        return rows


class NetRatingsClient:
    """DB-backed NCAA NET client with cached daily snapshots, safe team matching, and Quadrant helpers."""

    def __init__(self) -> None:
        self._conn_cache: dict[tuple[int, str], dict[str, Any] | None] = {}

    @staticmethod
    def clear_cache() -> None:
        _SNAPSHOT_CACHE.clear()

    @staticmethod
    def _build_snapshot_index(rows: list[dict[str, Any]], asof_date: str | None) -> dict[str, Any]:
        by_norm: dict[str, dict[str, Any]] = {}
        for row in rows:
            school = str(row.get("school") or row.get("team_name") or "").strip()
            if not school:
                continue
            item = {
                "school": school,
                "team_name": school,
                "rank": int(row["rank"]) if row.get("rank") is not None else None,
                "net_rank": int(row["rank"]) if row.get("rank") is not None else None,
                "prev": int(row["prev"]) if row.get("prev") is not None else None,
                "record": row.get("record"),
                "conf": row.get("conf"),
                "home": row.get("home"),
                "road": row.get("road"),
                "neutral": row.get("neutral"),
                "quad1": row.get("quad1"),
                "quad2": row.get("quad2"),
                "quad3": row.get("quad3"),
                "quad4": row.get("quad4"),
                "asof_date": str(row.get("asof_date") or asof_date or "")[:10] or None,
            }
            if item["rank"] is not None and item["prev"] is not None:
                item["prev_delta"] = item["prev"] - item["rank"]
            else:
                item["prev_delta"] = None

            norm_key = _normalize_net_name(school)
            if norm_key:
                by_norm.setdefault(norm_key, item)
                for alias in _NET_ALIASES.get(norm_key, ()):
                    a_norm = _normalize_net_name(alias)
                    if a_norm:
                        by_norm.setdefault(a_norm, item)
        return {"asof_date": asof_date, "rows": list(rows), "by_norm": by_norm}

    def _load_snapshot(self, asof_date: str | None = None, conn=None) -> dict[str, Any] | None:
        if os.environ.get("REQUIRE_DATABASE") == "0" and conn is None:
            return None

        raw_dt = str(asof_date or "").strip()
        target_date = (
            f"{raw_dt[:4]}-{raw_dt[4:6]}-{raw_dt[6:8]}"
            if len(raw_dt) == 8 and raw_dt.isdigit()
            else (raw_dt[:10] if raw_dt else None)
        )
        cache_key = target_date or "latest"
        now = time.monotonic()
        conn_cache = getattr(self, "_conn_cache", None)
        if conn_cache is None:
            conn_cache = {}
            self._conn_cache = conn_cache
        conn_key = (id(conn), cache_key) if conn is not None else None
        if conn is not None:
            if conn_key in conn_cache:
                return conn_cache[conn_key]
        else:
            cached = _SNAPSHOT_CACHE.get(cache_key)
            if cached and (now - cached[0]) < _CACHE_TTL_SECONDS:
                return cached[1]

        from src.database import _exec, get_db_connection

        def _query(db_conn) -> dict[str, Any] | None:
            resolved_date = None
            raw_rows: list[dict[str, Any]] = []
            try:
                if target_date:
                    drow = _exec(
                        db_conn,
                        "SELECT MAX(asof_date) AS d FROM ncaam_net_rankings_daily WHERE asof_date <= :d",
                        {"d": target_date},
                    ).fetchone()
                else:
                    drow = _exec(
                        db_conn,
                        "SELECT MAX(asof_date) AS d FROM ncaam_net_rankings_daily",
                    ).fetchone()
                resolved_date = dict(drow).get("d") if drow else None
                if resolved_date:
                    fetched = _exec(
                        db_conn,
                        "SELECT school, rank, prev, record, conf, home, road, neutral, quad1, quad2, quad3, quad4, asof_date FROM ncaam_net_rankings_daily WHERE asof_date = :d ORDER BY rank ASC NULLS LAST",
                        {"d": resolved_date},
                    ).fetchall()
                    raw_rows = [dict(r) for r in fetched]
            except Exception:
                raw_rows = []

            if not raw_rows and not target_date:
                try:
                    fetched = _exec(
                        db_conn,
                        "SELECT team_name AS school, rank, record, conf, road, neutral, home, quad1, quad2, quad3, quad4, updated_at FROM ncaam_net_rankings ORDER BY rank ASC NULLS LAST",
                    ).fetchall()
                    raw_rows = [dict(r) for r in fetched]
                    if raw_rows:
                        upd = raw_rows[0].get("updated_at")
                        resolved_date = str(upd)[:10] if upd else None
                except Exception:
                    raw_rows = []

            if not raw_rows:
                return None
            return self._build_snapshot_index(raw_rows, str(resolved_date)[:10] if resolved_date else None)

        try:
            if conn is not None:
                snap = _query(conn)
            else:
                with get_db_connection() as db_conn:
                    snap = _query(db_conn)
        except Exception:
            if conn_key is not None:
                conn_cache[conn_key] = None
            return None

        if conn_key is not None:
            conn_cache[conn_key] = snap
        elif snap:
            _SNAPSHOT_CACHE[cache_key] = (now, snap)
        return snap

    @staticmethod
    def _candidate_keys(team_name: str) -> list[str]:
        raw = str(team_name or "").strip()
        if not raw:
            return []

        norm = _normalize_net_name(raw)
        if not norm:
            return []

        keys: list[str] = [norm]
        for alias in _NET_ALIASES.get(norm, ()):
            a_norm = _normalize_net_name(alias)
            if a_norm and a_norm not in keys:
                keys.append(a_norm)

        # Strip trailing mascot word(s) while preserving state/direction/campus qualifiers.
        tokens = norm.split()
        for drop in (1, 2):
            if len(tokens) - drop < 1:
                break
            removed = tokens[-drop:]
            if any(tok in _QUALIFYING_TOKENS or len(tok) == 1 for tok in removed):
                break
            trimmed = " ".join(tokens[:-drop])
            if trimmed not in keys:
                keys.append(trimmed)
                for alias in _NET_ALIASES.get(trimmed, ()):
                    a_norm = _normalize_net_name(alias)
                    if a_norm and a_norm not in keys:
                        keys.append(a_norm)
        return keys

    def get_team_net(self, team_name: str, asof_date: str | None = None, conn=None) -> dict[str, Any] | None:
        snap = self._load_snapshot(asof_date=asof_date, conn=conn)
        if not snap:
            return None
        by_norm = snap.get("by_norm") or {}
        for key in self._candidate_keys(team_name):
            match = by_norm.get(key)
            if match:
                return dict(match)
        return None

    def get_matchup_context(
        self,
        home_team: str,
        away_team: str,
        is_neutral: bool = False,
        asof_date: str | None = None,
        home_kp_rank: int | None = None,
        away_kp_rank: int | None = None,
        game_month: int | None = None,
        conn=None,
    ) -> dict[str, Any] | None:
        home_row = self.get_team_net(home_team, asof_date=asof_date, conn=conn)
        away_row = self.get_team_net(away_team, asof_date=asof_date, conn=conn)
        if not home_row and not away_row:
            return None

        home_rank = home_row.get("rank") if home_row else None
        away_rank = away_row.get("rank") if away_row else None

        home_loc = "neutral" if is_neutral else "home"
        away_loc = "neutral" if is_neutral else "away"
        home_quad = compute_game_quadrant(away_rank, home_loc)
        away_quad = compute_game_quadrant(home_rank, away_loc)

        def _q1_q2_games(row: dict[str, Any] | None) -> int | None:
            if not row:
                return None
            total = 0
            found = False
            for qk in ("quad1", "quad2"):
                wl = parse_wl(row.get(qk))
                if wl is not None:
                    total += wl[0] + wl[1]
                    found = True
            return total if found else None

        def _kp_gap(net_rk: int | None, kp_rk: int | None) -> int | None:
            if net_rk is None or kp_rk is None:
                return None
            try:
                return int(kp_rk) - int(net_rk)
            except Exception:
                return None

        def _bubble_urgency(net_rk: int | None, quad: str | None) -> int:
            if game_month not in (1, 2, 3) or net_rk is None or quad not in ("Q1", "Q2"):
                return 0
            return 1 if 25 <= int(net_rk) <= 68 else 0

        def _pack(row: dict[str, Any] | None, quad: str | None, kp_rk: int | None) -> dict[str, Any] | None:
            if not row:
                return None
            nr = row.get("rank")
            out = dict(row)
            out["game_quad"] = quad
            out["q1_q2_games"] = _q1_q2_games(row)
            out["net_vs_kp_gap"] = _kp_gap(nr, kp_rk)
            out["bubble_urgency"] = _bubble_urgency(nr, quad)
            return out

        home_pack = _pack(home_row, home_quad, home_kp_rank)
        away_pack = _pack(away_row, away_quad, away_kp_rank)
        snap_date = (home_row or {}).get("asof_date") or (away_row or {}).get("asof_date")

        return {
            "asof_date": snap_date,
            "is_neutral": bool(is_neutral),
            "home": home_pack,
            "away": away_pack,
        }
