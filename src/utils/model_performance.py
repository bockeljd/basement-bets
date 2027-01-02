from __future__ import annotations

def payout_per_unit(price) -> float:
    """
    Calculates payout when risking 1 unit based on American odds.
    Fallbacks to -110 if price is None, 0, or non-numeric.
    """
    try:
        p = int(price)
    except (TypeError, ValueError):
        p = -110
    
    if p == 0:
        p = -110
        
    if p > 0:
        return p / 100.0
    else:
        return 100.0 / abs(p)

def norm_outcome(o: str) -> str:
    """
    Standardizes outcome strings strictly to WON, LOST, PUSH, VOID, or PENDING.
    WIN/WON -> WON
    LOSS/LOST -> LOST
    PUSH -> PUSH
    VOID -> VOID
    Anything else -> PENDING
    """
    s = str(o or '').upper().strip()
    if s in ('WIN', 'WON'): return 'WON'
    if s in ('LOSS', 'LOST'): return 'LOST'
    if s == 'PUSH': return 'PUSH'
    if s == 'VOID': return 'VOID'
    return 'PENDING'

def is_decided(o: str) -> bool:
    """Returns True only for WON, LOST, or PUSH."""
    return norm_outcome(o) in ('WON', 'LOST', 'PUSH')

def roi_per_unit(outcome: str, price) -> float:
    """
    Calculates ROI per unit wagered.
    WON -> payout_per_unit(price)
    LOST -> -1.0
    Else -> 0.0
    """
    o = norm_outcome(outcome)
    if o == 'WON':
        return payout_per_unit(price)
    if o == 'LOST':
        return -1.0
    return 0.0

def conf_bucket(c0) -> str:
    """
    Buckets confidence into High, Medium, or Low.
    Supports both 0-100 and 0-1 scales.
    0.85 -> High, 0.65 -> Medium, 40 -> Low.
    """
    try:
        n = float(c0)
    except (TypeError, ValueError):
        return 'Low'
    
    # Normalize 0.0-1.0 scale to 0-100
    if 0.0 < n <= 1.0:
        n *= 100
    
    if n >= 80: return 'High'
    if n >= 50: return 'Medium'
    return 'Low'


_SPORT_ALIASES = {
    "NCAAM": ("NCAAM", "NCAAB", "BASKETBALL_NCAAB", "CBB"),
    "MLB": ("MLB", "BASEBALL_MLB"),
    "NFL": ("NFL", "AMERICANFOOTBALL_NFL"),
    "NCAAF": ("NCAAF", "AMERICANFOOTBALL_NCAAF", "CFB"),
    "EPL": ("EPL", "SOCCER_EPL", "ENG.1"),
}
_ALIAS_TO_SPORT = {
    alias: canonical
    for canonical, aliases in _SPORT_ALIASES.items()
    for alias in aliases
}


def normalize_sport(sport, *, event_id=None) -> str:
    """Normalize sport/league aliases to canonical uppercase display codes."""
    raw = str(sport or "").strip().upper()
    if raw in _ALIAS_TO_SPORT:
        return _ALIAS_TO_SPORT[raw]
    if raw and raw not in ("NONE", "NULL", "UNKNOWN"):
        return raw

    eid = str(event_id or "").strip().lower()
    for canonical in _SPORT_ALIASES:
        slug = canonical.lower()
        if eid.startswith((f"{slug}:", f"action:{slug}:")):
            return canonical
    return "NCAAM"


def get_row_season(row: dict) -> str | None:
    """Derive canonical season label ('2026-27' for NCAAM, '2026' for calendar sports like MLB)."""
    if not isinstance(row, dict):
        return None
    existing = str(row.get("season") or "").strip()
    if existing:
        return existing

    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo

    sport = normalize_sport(row.get("sport") or row.get("league"), event_id=row.get("event_id"))
    day_str = str(row.get("day_et") or "").strip()[:10]
    ref_year = None
    ref_month = None

    if len(day_str) == 10 and day_str[4] == "-" and day_str[7] == "-":
        try:
            ref_year = int(day_str[:4])
            ref_month = int(day_str[5:7])
        except Exception:
            ref_year = None

    if ref_year is None:
        et_tz = ZoneInfo("America/New_York")
        for key in ("start_time", "game_time", "analyzed_at", "created_at"):
            val = row.get(key)
            if not val:
                continue
            try:
                if isinstance(val, datetime):
                    dt = val
                else:
                    dt = datetime.fromisoformat(str(val).strip().replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                et_dt = dt.astimezone(et_tz)
                ref_year = et_dt.year
                ref_month = et_dt.month
                break
            except Exception:
                s = str(val).strip()[:10]
                if len(s) >= 7 and s[4] == "-":
                    try:
                        ref_year = int(s[:4])
                        ref_month = int(s[5:7])
                        break
                    except Exception:
                        continue

    if ref_year is None or ref_month is None:
        return None

    if sport == "NCAAM":
        end_year = ref_year + 1 if ref_month >= 7 else ref_year
        return f"{end_year - 1}-{str(end_year)[-2:]}"

    return str(ref_year)


def sport_query_aliases(sport: str) -> tuple[str, ...]:
    """Return uppercase league aliases matching a canonical sport filter in SQL queries."""
    canonical = normalize_sport(sport)
    return _SPORT_ALIASES.get(canonical, (canonical,))


def normalize_market_type(market_type, *, is_parlay: bool = False, bet_type=None) -> str:
    """Normalize legacy and vendor market labels into canonical UI categories."""
    if is_parlay or "PARLAY" in str(bet_type or "").upper():
        return "PARLAY"

    raw = str(market_type or "").strip().upper()
    if not raw or raw in ("AUTO", "NONE", "UNKNOWN"):
        return "OTHER"
    if raw in ("H2H", "ML", "MONEYLINE", "MONEY LINE") or "MONEYLINE" in raw:
        return "MONEYLINE"
    if "1H" in raw:
        if "SPREAD" in raw:
            return "SPREAD_1H"
        if "TOTAL" in raw or "OVER" in raw or "UNDER" in raw:
            return "TOTAL_1H"
    if "SPREAD" in raw:
        return "SPREAD"
    if "TOTAL" in raw or raw in ("OVER", "UNDER", "OU", "O/U"):
        return "TOTAL"
    if "PARLAY" in raw:
        return "PARLAY"
    return raw


def format_matchup(row: dict) -> str:
    """Return a clean 'Away @ Home' matchup label from row fields."""
    for key in ("matchup", "game"):
        val = str(row.get(key) or "").strip()
        if val and val not in ("—", "-"):
            return val
    away = str(row.get("away_team") or "").strip()
    home = str(row.get("home_team") or "").strip()
    if away and home:
        return f"{away} @ {home}"
    return away or home or ""


def normalize_confidence_pct(val):
    """Normalize confidence to a 0-100 scale when present."""
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except Exception:
        return None
    if 0.0 < num <= 1.0:
        return round(num * 100.0, 1)
    return round(num, 1)


def _first_present(*vals):
    for v in vals:
        if v is None:
            continue
        if isinstance(v, str) and not v.strip():
            continue
        return v
    return None


def _meaningful_pick_text(val) -> str:
    s = str(val or "").strip()
    if s.upper() in ("", "NONE", "NULL", "-", "—"):
        return ""
    return s


def _as_dict(val) -> dict:
    if isinstance(val, dict):
        return val
    if isinstance(val, str):
        txt = val.strip()
        if txt.startswith("{"):
            try:
                import json as _json
                parsed = _json.loads(txt)
                return parsed if isinstance(parsed, dict) else {}
            except Exception:
                return {}
    return {}


def _extract_movement_tags(row: dict) -> list[str]:
    """Extract normalized movement/risk tags from row, rec_json, or snapshot."""
    if not isinstance(row, dict):
        return []
    raw_tags = row.get("movement_tags") or row.get("sanity_reasons")
    for container_key in ("rec_json", "snapshot"):
        if raw_tags:
            break
        container = _as_dict(row.get(container_key))
        if container:
            raw_tags = container.get("movement_tags") or container.get("sanity_reasons")
    if isinstance(raw_tags, str):
        return [t.strip() for t in raw_tags.split(",") if t.strip()]
    if isinstance(raw_tags, (list, tuple, set)):
        return [str(t).strip() for t in raw_tags if t is not None and str(t).strip()]
    return []


def has_top6_risk_flag(row: dict) -> bool:
    """Return True if a play carries contra sharp-money or reverse-steam risk flags."""
    if not isinstance(row, dict):
        return False
    if row.get("top6_eligible") is False:
        return True
    for container_key in ("rec_json", "snapshot"):
        container = _as_dict(row.get(container_key))
        if container.get("top6_eligible") is False:
            return True
    for tag in _extract_movement_tags(row):
        low = tag.lower()
        if low in ("contra_sharp_money", "contra_sharp_line") or low.startswith("reverse_steam="):
            return True
    return False


def compute_top6_quality_score(row: dict) -> float:
    """Compute quality-weighted ranking score (curbs extreme-edge outliers & blowouts; rewards model consensus)."""
    if not isinstance(row, dict):
        return -999.0

    rec_obj = row.get("rec_json") if isinstance(row.get("rec_json"), dict) else {}
    ctx_obj = row.get("context") if isinstance(row.get("context"), dict) else {}

    raw_ev = _first_present(row.get("ev_per_unit"), row.get("ev"), rec_obj.get("ev_per_unit"), rec_obj.get("ev"))
    try:
        ev = float(raw_ev or 0.0)
        if abs(ev) > 1.5:
            ev /= 100.0
    except Exception:
        ev = 0.0

    # Diminishing returns above +8.5% EV and damper above +10.5% so extreme outliers don't steal #1
    if ev <= 0.085:
        eff_ev = ev
    elif ev <= 0.105:
        eff_ev = 0.085 + (ev - 0.085) * 0.30
    else:
        eff_ev = 0.085 + (0.020 * 0.30) - (ev - 0.105) * 0.20
    score = eff_ev

    lb10 = _first_present(row.get("win_prob_lb10"), rec_obj.get("win_prob_lb10"))
    wp_val = _first_present(row.get("win_prob"), rec_obj.get("win_prob"))
    try:
        if lb10 is not None:
            score += max(0.0, float(lb10) - 0.52) * 0.50
        else:
            c0 = normalize_confidence_pct(
                _first_present(
                    row.get("confidence_0_100"),
                    row.get("confidence"),
                    rec_obj.get("confidence_0_100"),
                    rec_obj.get("confidence"),
                )
            )
            if c0 is not None:
                score += max(0.0, float(c0) - 55.0) * 0.0004
    except Exception:
        pass
    try:
        if wp_val is not None:
            score += max(0.0, float(wp_val) - 0.52) * 0.20
    except Exception:
        pass

    mkt = normalize_market_type(
        _first_present(
            row.get("market_type"),
            row.get("market"),
            row.get("bet_type"),
            rec_obj.get("market_type"),
            rec_obj.get("bet_type"),
        )
    )
    rec_side = rec_obj.get("side")
    side_text = str(
        _first_present(
            row.get("side"),
            rec_side,
            row.get("selection"),
            row.get("pick"),
            rec_obj.get("selection"),
            rec_obj.get("pick"),
        )
        or ""
    ).upper()
    raw_line = _first_present(
        row.get("market_line"),
        row.get("bet_line"),
        row.get("line"),
        rec_obj.get("market_line"),
        rec_obj.get("bet_line"),
        rec_obj.get("line"),
    )
    if mkt in ("TOTAL", "TOTAL_1H"):
        if "UNDER" in side_text:
            score += 0.003
        try:
            if raw_line is not None:
                tot_line = abs(float(raw_line))
                if 136.0 <= tot_line <= 154.5:
                    score += 0.004
                elif "UNDER" in side_text and tot_line >= 155.0:
                    score -= 0.016
        except Exception:
            pass
    elif mkt in ("SPREAD", "SPREAD_1H"):
        try:
            if raw_line is not None:
                signed_line = float(raw_line)
                abs_line = abs(signed_line)
                if abs_line < 6.0:
                    score += 0.010
                elif 6.0 <= abs_line < 14.0:
                    score -= 0.004
                elif 14.0 <= abs_line < 22.0:
                    score -= 0.018
                elif abs_line >= 22.0:
                    score -= 0.030

                side_hint = str(_first_present(row.get("side"), rec_side) or "").strip().lower()
                is_away = None
                if side_hint in ("away", "home"):
                    is_away = side_hint == "away"
                else:
                    sel_low = str(_first_present(row.get("selection"), row.get("pick")) or "").strip().lower()
                    away_team = str(row.get("away_team") or "").strip().lower()
                    home_team = str(row.get("home_team") or "").strip().lower()
                    if not away_team and not home_team:
                        matchup_txt = str(row.get("matchup") or "").strip().lower()
                        if " @ " in matchup_txt:
                            away_team, home_team = [p.strip() for p in matchup_txt.split(" @ ", 1)]
                        elif " vs " in matchup_txt:
                            away_team, home_team = [p.strip() for p in matchup_txt.split(" vs ", 1)]
                    if away_team and sel_low.startswith(away_team):
                        is_away = True
                    elif home_team and sel_low.startswith(home_team):
                        is_away = False

                if signed_line > 0:
                    score += 0.008 if (is_away is False) else 0.004
                elif signed_line < 0 and is_away:
                    score -= 0.016
        except Exception:
            pass

    if mkt in ("TOTAL", "TOTAL_1H"):
        raw_agree = _first_present(
            row.get("conviction_sources_total"),
            rec_obj.get("conviction_sources_total"),
            ctx_obj.get("conviction_sources_total"),
        )
    else:
        raw_agree = _first_present(
            row.get("conviction_sources"),
            rec_obj.get("conviction_sources"),
            ctx_obj.get("conviction_sources"),
        )
    try:
        if raw_agree is not None:
            agree_n = int(raw_agree)
            if agree_n >= 3:
                score += 0.012
            elif agree_n == 2:
                score += 0.006
    except Exception:
        pass

    tags = [t.lower() for t in _extract_movement_tags(row)]
    if "top_down_spread_edge" in tags:
        score += 0.020
    if "sharp_backing" in tags:
        score += 0.012
    if "rlm_confirmed" in tags:
        score += 0.006
    if "sharp_price_edge" in tags:
        score += 0.008
    if "contra_sharp_money" in tags:
        score -= 0.030
    if "contra_sharp_line" in tags:
        score -= 0.018
    if any(t.startswith("reverse_steam=") for t in tags):
        score -= 0.020
    is_sr = (
        bool(row.get("is_smart_risk"))
        or bool(rec_obj.get("is_smart_risk"))
        or str(_first_present(row.get("risk_tier"), rec_obj.get("risk_tier")) or "").strip().upper() == "SMART_RISK"
        or ("smart_risk_high_return" in tags)
    )
    if is_sr:
        score -= 0.015

    return round(score, 6)


def rank_top6_items(rows: list, limit: int | None = 6) -> list:
    """Filter out contra/reverse-steam traps and rank remaining picks by quality score (1 per event)."""
    eligible = [r for r in (rows or []) if not has_top6_risk_flag(r)]
    eligible.sort(
        key=lambda x: (compute_top6_quality_score(x), float(_first_present(x.get("ev_per_unit"), x.get("ev")) or 0.0)),
        reverse=True,
    )
    picked = []
    seen_events = set()
    for row in eligible:
        eid = str(row.get("event_id") or "").strip()
        if eid and eid in seen_events:
            continue
        if eid:
            seen_events.add(eid)
        item = dict(row)
        item["rank"] = len(picked) + 1
        picked.append(item)
        if limit is not None and len(picked) >= int(limit):
            break
    return picked


def normalize_history_row(row: dict) -> dict:
    """Normalize a single history/slate pick row for consistent analytics and UI rendering."""
    out = dict(row or {})
    snap_obj = _as_dict(out.get("snapshot"))
    rec_obj = _as_dict(out.get("rec_json"))
    inp_obj = _as_dict(out.get("inputs_json"))

    def _from_containers(*keys):
        for k in keys:
            v = out.get(k)
            if v is not None and (not isinstance(v, str) or v.strip()):
                return v
        for c in (rec_obj, snap_obj, inp_obj):
            if not c:
                continue
            for k in keys:
                v = c.get(k)
                if v is not None and (not isinstance(v, str) or v.strip()):
                    return v
        return None

    if snap_obj.get("win_prob") is not None:
        out["win_prob"] = snap_obj["win_prob"]
    out["book"] = snap_obj.get("book") or _from_containers("book")
    out["model_version"] = snap_obj.get("model_version") or _from_containers("model_version")
    out["market_type"] = normalize_market_type(
        _first_present(out.get("market_type"), out.get("market"), out.get("bet_type")),
        is_parlay=bool(out.get("is_parlay")),
        bet_type=out.get("bet_type"),
    )
    out["outcome"] = norm_outcome(out.get("graded_result") or out.get("outcome") or out.get("result"))
    out["sport"] = normalize_sport(
        _first_present(out.get("sport"), out.get("league")),
        event_id=out.get("event_id"),
    )

    matchup = format_matchup(out)
    if matchup:
        out["matchup"] = matchup

    eff_price = _first_present(out.get("bet_price"), out.get("price"))
    if eff_price is not None:
        out["bet_price"] = eff_price
        out["price"] = eff_price

    eff_line = _first_present(out.get("bet_line"), out.get("line"))
    if eff_line is not None:
        out["bet_line"] = eff_line

    sel = _meaningful_pick_text(out.get("selection"))
    pick = _meaningful_pick_text(out.get("pick"))
    bet_on = _meaningful_pick_text(out.get("bet_on"))
    best_pick = sel or bet_on or pick
    if best_pick:
        low = best_pick.lower()
        if low == "home" and out.get("home_team"):
            best_pick = str(out["home_team"]).strip()
        elif low == "away" and out.get("away_team"):
            best_pick = str(out["away_team"]).strip()
        elif low in ("over", "under"):
            best_pick = low.capitalize()
        out["selection"] = best_pick if (not sel or sel.lower() in ("home", "away", "over", "under")) else sel
        if not pick:
            out["pick"] = best_pick
        if not bet_on:
            out["bet_on"] = best_pick

    conf = normalize_confidence_pct(
        _from_containers("confidence_0_100", "confidence")
    )
    if conf is not None:
        out["confidence_0_100"] = conf

    ev_raw = _from_containers("ev_per_unit", "ev")
    if ev_raw is None:
        edge_str = _from_containers("edge")
        if edge_str is not None:
            try:
                ev_raw = float(str(edge_str).replace("%", "").replace("+", "").strip()) / 100.0
            except Exception:
                ev_raw = None
    if ev_raw is not None:
        out["ev_per_unit"] = ev_raw

    for meta_key, alias_keys in (
        ("side", ("side",)),
        ("win_prob_lb10", ("win_prob_lb10",)),
        ("suggested_units", ("suggested_units", "recommended_units")),
        ("bet_timing", ("bet_timing",)),
        ("bet_timing_action", ("bet_timing_action",)),
        ("conviction_sources", ("conviction_sources",)),
        ("conviction_sources_total", ("conviction_sources_total",)),
    ):
        if out.get(meta_key) is None:
            meta_val = _from_containers(*alias_keys)
            if meta_val is not None:
                out[meta_key] = meta_val

    if (out["market_type"] in ("OTHER", "AUTO", "") or out.get("bet_line") is None) and best_pick:
        try:
            from src.services.grading_backfill import infer_market_type_and_line

            inferred_mkt, inferred_line = infer_market_type_and_line(
                out.get("market_type"),
                pick=out.get("pick"),
                selection=out.get("selection"),
                bet_line=out.get("bet_line"),
            )
            if out["market_type"] in ("OTHER", "AUTO", "") and inferred_mkt and inferred_mkt not in ("OTHER", "AUTO", ""):
                out["market_type"] = inferred_mkt
            if out.get("bet_line") is None and inferred_line is not None:
                out["bet_line"] = inferred_line
        except Exception:
            pass

    season_val = get_row_season(out)
    if season_val:
        out["season"] = season_val

    tags = _extract_movement_tags(out)
    if tags:
        out["movement_tags"] = tags
    raw_tier = str(
        _first_present(
            out.get("risk_tier"),
            rec_obj.get("risk_tier"),
            snap_obj.get("risk_tier"),
            inp_obj.get("risk_tier"),
        ) or ""
    ).strip().upper()
    is_sr = (
        bool(out.get("is_smart_risk"))
        or bool(rec_obj.get("is_smart_risk"))
        or bool(snap_obj.get("is_smart_risk"))
        or bool(inp_obj.get("is_smart_risk"))
        or raw_tier == "SMART_RISK"
        or any(str(t).strip().lower() == "smart_risk_high_return" for t in tags)
    )
    out["is_smart_risk"] = is_sr
    out["risk_tier"] = "SMART_RISK" if is_sr else "CORE"

    try:
        from src.utils.bet_timing import extract_bet_timing_action

        timing_action = extract_bet_timing_action(out)
        if timing_action:
            out["bet_timing_action"] = timing_action
    except Exception:
        pass

    if out.get("clv_points") is None and out.get("close_line") is not None and out.get("bet_line") is not None:
        try:
            cl = float(out["close_line"])
            bl = float(out["bet_line"])
            if out["market_type"] in ("SPREAD", "SPREAD_1H"):
                out["clv_points"] = round(bl - cl, 2)
            elif out["market_type"] in ("TOTAL", "TOTAL_1H"):
                sel_up = str(out.get("selection") or out.get("pick") or "").upper()
                if "UNDER" in sel_up:
                    out["clv_points"] = round(bl - cl, 2)
                elif "OVER" in sel_up:
                    out["clv_points"] = round(cl - bl, 2)
        except Exception:
            pass

    def _american_implied_prob(raw_odds: Any) -> Optional[float]:
        try:
            o = float(raw_odds)
        except Exception:
            return None
        if o == 0 or abs(o) < 100:
            return None
        return (-o) / (-o + 100.0) if o < 0 else 100.0 / (o + 100.0)

    # Normalize closing price from column or snapshot close_quotes map
    raw_close_price = out.get("close_price")
    if raw_close_price is None and isinstance(snap_obj.get("close_quotes"), dict):
        cq_map = snap_obj.get("close_quotes") or {}
        book_low = str(out.get("book") or "").strip().lower()
        book_quote = cq_map.get(book_low) if isinstance(cq_map.get(book_low), dict) else None
        if book_quote is None:
            for cand in cq_map.values():
                if isinstance(cand, dict) and cand.get("price") is not None:
                    book_quote = cand
                    break
        if isinstance(book_quote, dict):
            raw_close_price = book_quote.get("price")

    if raw_close_price is not None:
        try:
            cp_num = int(round(float(raw_close_price)))
            if abs(cp_num) >= 100:
                out["close_price"] = cp_num
        except Exception:
            pass

    if out.get("clv_cents") is None:
        p_bet = _american_implied_prob(out.get("bet_price") if out.get("bet_price") is not None else out.get("price"))
        p_close = _american_implied_prob(out.get("close_price"))
        price_cents = (p_close - p_bet) * 100.0 if (p_bet is not None and p_close is not None) else None

        clv_pts_val = None
        if out.get("clv_points") is not None:
            try:
                clv_pts_val = float(out["clv_points"])
            except Exception:
                clv_pts_val = None

        mkt_norm = out.get("market_type")
        if mkt_norm == "MONEYLINE":
            if price_cents is not None:
                out["clv_cents"] = round(price_cents, 2)
            elif clv_pts_val is not None:
                out["clv_cents"] = round(clv_pts_val, 2)
        elif mkt_norm in ("SPREAD", "SPREAD_1H"):
            line_cents = (clv_pts_val * 3.1) if clv_pts_val is not None else None
            if line_cents is not None or price_cents is not None:
                out["clv_cents"] = round((line_cents or 0.0) + (price_cents or 0.0), 2)
        elif mkt_norm in ("TOTAL", "TOTAL_1H"):
            line_cents = (clv_pts_val * 2.5) if clv_pts_val is not None else None
            if line_cents is not None or price_cents is not None:
                out["clv_cents"] = round((line_cents or 0.0) + (price_cents or 0.0), 2)
        elif price_cents is not None:
            out["clv_cents"] = round(price_cents, 2)

    if "top6_eligible" not in out:
        out["top6_eligible"] = not has_top6_risk_flag(out)
    elif out.get("top6_eligible") is not False and has_top6_risk_flag(out):
        out["top6_eligible"] = False
    out["quality_score"] = compute_top6_quality_score(out)

    if out["sport"] != "EPL" and str(out.get("score") or "").strip() == "0-0":
        out["score"] = None
        if out["outcome"] in ("WON", "LOST", "PUSH"):
            out["outcome"] = "VOID"

    if out["outcome"] == "PENDING":
        from datetime import datetime, timedelta, timezone
        from src.services.grading_backfill import _parse_dt_utc

        mkt = out["market_type"]
        has_score = bool(out.get("score") and "-" in str(out.get("score")))
        ref_dt = _parse_dt_utc(out.get("start_time")) or _parse_dt_utc(out.get("day_et"))
        now_utc = datetime.now(timezone.utc)

        if mkt in ("SPREAD_1H", "TOTAL_1H"):
            h1h = out.get("home_score_1h")
            a1h = out.get("away_score_1h")
            if h1h is not None and a1h is not None:
                try:
                    h1_int = int(float(h1h))
                    a1_int = int(float(a1h))
                    if h1_int >= 0 and a1_int >= 0 and (h1_int + a1_int) > 0:
                        from src.services.grading_backfill import grade_score_prediction

                        base_mkt = "SPREAD" if mkt == "SPREAD_1H" else "TOTAL"
                        clean_pick = str(out.get("pick") or "").replace(" 1H", "").replace("1H ", "").strip()
                        clean_sel = str(out.get("selection") or "").replace(" 1H", "").replace("1H ", "").strip()
                        graded = grade_score_prediction(
                            market_type=base_mkt,
                            pick=clean_pick,
                            selection=clean_sel,
                            bet_line=out.get("bet_line"),
                            home_team=out.get("home_team"),
                            away_team=out.get("away_team"),
                            home_score=h1_int,
                            away_score=a1_int,
                            is_mlb=False,
                        )
                        if graded in ("WON", "LOST", "PUSH", "VOID"):
                            out["outcome"] = graded
                except Exception:
                    pass
        elif has_score:
            is_final = out.get("final") is True or (ref_dt is not None and ref_dt < now_utc - timedelta(hours=8))
            if is_final:
                try:
                    parts = str(out["score"]).split("-", 1)
                    a_sc = int(float(parts[0].strip()))
                    h_sc = int(float(parts[1].strip()))
                    from src.services.grading_backfill import grade_score_prediction, is_valid_final_score

                    if is_valid_final_score(h_sc, a_sc, league=out.get("sport")):
                        if mkt in ("SPREAD", "TOTAL", "MONEYLINE"):
                            is_mlb = str(out.get("sport") or "").upper() == "MLB" or str(out.get("event_id") or "").startswith(("mlb:", "action:mlb:"))
                            graded = grade_score_prediction(
                                market_type=mkt,
                                pick=out.get("pick"),
                                selection=out.get("selection"),
                                bet_line=out.get("bet_line"),
                                home_team=out.get("home_team"),
                                away_team=out.get("away_team"),
                                home_score=h_sc,
                                away_score=a_sc,
                                is_mlb=is_mlb,
                            )
                            if graded in ("WON", "LOST", "PUSH", "VOID"):
                                out["outcome"] = graded
                except Exception:
                    pass
        elif out.get("final") is not True and ref_dt is not None and ref_dt < now_utc - timedelta(days=14):
            # Genuinely postponed/cancelled legacy slate items (>14d old with no score reported)
            out["outcome"] = "VOID"

    out.pop("snapshot", None)
    return out


def _semantic_row_key(row: dict):
    eid = str(row.get("event_id") or "").strip()
    mt = str(row.get("market_type") or "").strip().upper()
    if not eid or not mt:
        return None
    if mt == "OTHER":
        sel = _meaningful_pick_text(row.get("selection") or row.get("pick"))
        return (eid, mt, sel)
    return (eid, mt)


def _canonical_row_day(row: dict) -> str | None:
    """Resolve canonical ET day key (YYYY-MM-DD) for history slate matching."""
    from datetime import datetime, timezone

    raw_day = row.get("day_et")
    if raw_day and len(str(raw_day).strip()) >= 10:
        return str(raw_day).strip()[:10]

    for key in ("start_time", "analyzed_at", "created_at"):
        val = row.get(key)
        if not val:
            continue
        if hasattr(val, "astimezone"):
            try:
                from zoneinfo import ZoneInfo

                dt = val if getattr(val, "tzinfo", None) else val.replace(tzinfo=timezone.utc)
                return dt.astimezone(ZoneInfo("America/New_York")).strftime("%Y-%m-%d")
            except Exception:
                return val.strftime("%Y-%m-%d")
        txt = str(val).strip()
        if len(txt) >= 10 and "T" in txt:
            try:
                from zoneinfo import ZoneInfo

                dt = datetime.fromisoformat(txt.replace("Z", "+00:00"))
                if getattr(dt, "tzinfo", None) is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt.astimezone(ZoneInfo("America/New_York")).strftime("%Y-%m-%d")
            except Exception:
                return txt[:10]
        if len(txt) >= 10:
            return txt[:10]
    return None


def _sport_day_key(row: dict):
    sp = normalize_sport(row.get("sport"), event_id=row.get("event_id"))
    if not sp or sp in ("UNKNOWN", "OTHER"):
        return None
    day = _canonical_row_day(row)
    if not day:
        return None
    return (sp, day)


def dedupe_and_merge_history(canonical_rows: list, fallback_rows: list, extra_covered_sport_days=None) -> list:
    """Normalize and merge canonical slate rows with fallback predictions without leaking un-published picks onto covered days."""
    merged = []
    seen_ids = set()
    seen_sem = set()
    daily_pick_eids = set()
    covered_sport_days = set(extra_covered_sport_days or ())

    for raw in canonical_rows or []:
        row = normalize_history_row(raw)
        row["source_type"] = "canonical_slate"
        rid = row.get("id")
        eid = str(row.get("event_id") or "").strip()
        sem = _semantic_row_key(row)
        sd = _sport_day_key(row)
        if sd:
            covered_sport_days.add(sd)
        if rid and rid in seen_ids:
            continue
        if sem and sem in seen_sem:
            continue
        if rid:
            seen_ids.add(rid)
        if sem:
            seen_sem.add(sem)
        if row.get("canonical_source") == "daily_top_picks" and eid:
            daily_pick_eids.add(eid)
        merged.append(row)

    for raw in fallback_rows or []:
        row = normalize_history_row(raw)
        row["source_type"] = raw.get("source_type") or "fallback_prediction"
        rid = row.get("id")
        eid = str(row.get("event_id") or "").strip()
        sem = _semantic_row_key(row)
        sd = _sport_day_key(row)
        if sd and sd in covered_sport_days:
            # Covered day already has an official slate (recommended_slates / daily_top_picks);
            # never backfill un-published model_predictions rows onto it.
            continue
        if eid and eid in daily_pick_eids:
            # Canonical daily_top_picks already holds this game's single official pick.
            continue
        if rid and rid in seen_ids:
            continue
        if sem and sem in seen_sem:
            continue
        if rid:
            seen_ids.add(rid)
        if sem:
            seen_sem.add(sem)
        merged.append(row)

    return merged


def compute_live_quote_status(
    market_type: str,
    side: str,
    locked_line,
    locked_price,
    locked_book: str,
    latest_quote: dict | None,
) -> dict | None:
    """Compare a locked recommendation against the latest retail sportsbook quote."""
    if not latest_quote or not isinstance(latest_quote, dict):
        return None
    try:
        latest_price = int(latest_quote.get("price"))
        locked_p = int(locked_price)
    except Exception:
        return None

    mkt = str(market_type or "").strip().upper()
    side_u = str(side or "").strip().upper()
    latest_book = str(latest_quote.get("book") or locked_book or "").strip()
    locked_b = str(locked_book or "").strip()
    cap_raw = latest_quote.get("captured_at")
    captured_at = cap_raw.isoformat() if hasattr(cap_raw, "isoformat") else (str(cap_raw) if cap_raw else None)
    price_delta = latest_price - locked_p

    is_ml = mkt in ("MONEYLINE", "ML", "H2H")
    if is_ml:
        latest_line = None
        line_delta = None
        if price_delta >= 5:
            status, label = "BETTER", "Better Price"
        elif price_delta >= -5:
            status, label = "AVAILABLE", "Available"
        elif price_delta >= -15:
            status, label = "MOVED_SLIGHT", "Slightly Worse"
        else:
            status, label = "MOVED_PAST", "Line Moved Past"
    else:
        try:
            latest_line = float(latest_quote.get("line_value") if latest_quote.get("line_value") is not None else latest_quote.get("line"))
            locked_l = float(locked_line)
        except Exception:
            return None
        if mkt in ("TOTAL", "TOTAL_1H"):
            line_delta = round(locked_l - latest_line, 2) if side_u == "OVER" else round(latest_line - locked_l, 2)
        else:
            line_delta = round(latest_line - locked_l, 2)

        if line_delta >= 0.5 or (abs(line_delta) < 1e-6 and price_delta >= 5):
            status, label = "BETTER", "Better Line"
        elif abs(line_delta) < 1e-6 and price_delta >= -5:
            status, label = "AVAILABLE", "Available"
        elif (abs(line_delta) < 1e-6 and price_delta < -5) or (-0.5 <= line_delta < 0):
            status, label = "MOVED_SLIGHT", "Slightly Moved"
        else:
            status, label = "MOVED_PAST", "Line Moved Past"

    return {
        "book": latest_book or locked_b,
        "line": latest_line,
        "price": latest_price,
        "captured_at": captured_at,
        "same_book": bool(locked_b and latest_book and locked_b.lower() == latest_book.lower()),
        "line_delta": line_delta,
        "price_delta": price_delta,
        "status": status,
        "label": label,
    }
