import requests
import datetime
from typing import List, Dict, Optional, Any

class OddsFetcherService:
    """
    Fetches odds from Action Network (primary).
    """
    HEADERS = {
        'Authority': 'api.actionnetwork.com',
        'Accept': 'application/json',
        'Origin': 'https://www.actionnetwork.com',
        'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/95.0.4638.69 Safari/537.36'
    }
    
    SPORT_MAP = {
        'NBA': 'nba',
        'NFL': 'nfl',
        'MLB': 'mlb',
        'NCAAM': 'ncaab',
        'NCAAF': 'ncaaf',
        'EPL': 'soccer'
    }

    def fetch_odds(self, league: str, start_date: str = None, end_date: str = None) -> List[Dict]:
        """
        Fetch odds for a league over a date range.
        Dates in 'YYYYMMDD' format.
        """
        api_sport = self.SPORT_MAP.get(league, league.lower())
        
        # Determine Date Range (use US/Eastern so late-evening ET runs on UTC servers fetch today's ET slate + tomorrow)
        from zoneinfo import ZoneInfo
        if not start_date:
            today_et = datetime.datetime.now(ZoneInfo("America/New_York")).date()
            tomorrow_et = today_et + datetime.timedelta(days=1)
            dates = [today_et.strftime("%Y%m%d"), tomorrow_et.strftime("%Y%m%d")]
        else:
            s_clean = str(start_date).replace("-", "").strip()[:8]
            dates = [s_clean]
            if end_date:
                e_clean = str(end_date).replace("-", "").strip()[:8]
                if e_clean != s_clean:
                    try:
                        s_dt = datetime.datetime.strptime(s_clean, "%Y%m%d").date()
                        e_dt = datetime.datetime.strptime(e_clean, "%Y%m%d").date()
                        cur_dt = s_dt + datetime.timedelta(days=1)
                        while cur_dt <= e_dt and len(dates) < 7:
                            dates.append(cur_dt.strftime("%Y%m%d"))
                            cur_dt += datetime.timedelta(days=1)
                    except Exception:
                        pass

        from requests.adapters import HTTPAdapter
        from urllib3.util.retry import Retry

        all_games = []
        session = requests.Session()
        if api_sport == "ncaab":
            retries = Retry(total=2, backoff_factor=0.5, status_forcelist=(429, 500, 502, 503, 504),
                            allowed_methods={"GET"}, respect_retry_after_header=False)
            session.mount("https://", HTTPAdapter(max_retries=retries))
        for date_str in dates:
            # Prefer the newer v2 endpoint for NCAAM/NCAAB so we get the full D1 slate.
            # v1 often returns a subset.
            if api_sport == 'ncaab':
                url = f"https://api.actionnetwork.com/web/v2/scoreboard/ncaab"
                params = {
                    "bookIds": "15,30,79,2988,75,123,71,68,69",
                    "periods": "event,firsthalf",
                    "date": date_str,
                    "division": "D1",
                }
            else:
                url = f"https://api.actionnetwork.com/web/v1/scoreboard/{api_sport}"
                params = {"date": date_str}

            try:
                try:
                    resp = session.get(url, params=params, headers=self.HEADERS, timeout=15)
                    resp.raise_for_status()
                except requests.RequestException:
                    if api_sport != 'ncaab':
                        raise
                    # The full D1 scoreboard can time out even while retail game lines are available.
                    fallback = {**params, "bookIds": "68,69", "periods": "event"}
                    resp = session.get(url, params=fallback, headers=self.HEADERS, timeout=15)
                    resp.raise_for_status()
                    print(f"[OddsFetcher] Used DraftKings/FanDuel full-game fallback for {date_str}")
                data = resp.json()

                games = data.get('games', [])
                for game in games:
                    parsed = self._parse_game(game)
                    if parsed:
                        all_games.append(parsed)
            except Exception as e:
                print(f"[OddsFetcher] Error fetching {league} on {date_str}: {e}")

        session.close()
        return all_games

    ACTION_BOOK_NAMES = {
        "15": "consensus",
        "30": "action_open",
        "68": "DraftKings",
        "69": "FanDuel",
        "71": "BetRivers",
        "75": "BetMGM",
        "79": "bet365",
        "123": "Caesars",
        "2988": "action_book_2988",
    }

    @staticmethod
    def _extract_market_dict(market_obj: Any, period: str = 'event') -> Optional[Dict[str, Any]]:
        if not isinstance(market_obj, dict):
            return None
        ev = market_obj.get(period) or {}
        if not isinstance(ev, dict):
            return None

        home_ml = away_ml = None
        home_sp = away_sp = None
        home_sp_odds = away_sp_odds = None
        total_line = over_line = under_line = over_odds = under_odds = None

        for it in (ev.get('moneyline') or []):
            side = it.get('side')
            if side == 'home':
                home_ml = it.get('odds')
            elif side == 'away':
                away_ml = it.get('odds')

        for it in (ev.get('spread') or []):
            side = it.get('side')
            if side == 'home':
                home_sp = it.get('value')
                home_sp_odds = it.get('odds')
            elif side == 'away':
                away_sp = it.get('value')
                away_sp_odds = it.get('odds')

        for it in (ev.get('total') or []):
            side = it.get('side')
            if total_line is None and it.get('value') is not None:
                total_line = it.get('value')
            if side == 'over':
                over_line = it.get('value')
                over_odds = it.get('odds')
            elif side == 'under':
                under_line = it.get('value')
                under_odds = it.get('odds')

        if (
            home_sp is None
            and total_line is None
            and home_ml is None
            and away_ml is None
        ):
            return None

        return {
            'home_money_line': home_ml,
            'away_money_line': away_ml,
            'home_spread': home_sp,
            'away_spread': away_sp,
            'home_spread_odds': home_sp_odds,
            'away_spread_odds': away_sp_odds,
            'total_score': total_line,
            'over_line': over_line,
            'under_line': under_line,
            'over_odds': over_odds,
            'under_odds': under_odds,
        }

    def _parse_game(self, game: Dict) -> Optional[Dict]:
        try:
            home = next((t for t in game.get('teams', []) if t['id'] == game['home_team_id']), {})
            away = next((t for t in game.get('teams', []) if t['id'] == game['away_team_id']), {})

            # v1: odds lives under game['odds'][0]
            odds_list = game.get('odds', [])
            valid_odd = odds_list[0] if odds_list else {}

            # v2: betting data is under game['markets'][<book_id>]['event'|'firsthalf'][moneyline/spread/total]
            mk = game.get('markets') or {}
            book_lines: Dict[str, Dict[str, Any]] = {}
            book_lines_1h: Dict[str, Dict[str, Any]] = {}
            open_lines: Optional[Dict[str, Any]] = None

            if isinstance(mk, dict):
                for raw_bid, mobj in mk.items():
                    bid = str(raw_bid).strip()
                    extracted = self._extract_market_dict(mobj, period='event')
                    if extracted:
                        if bid == '30':
                            open_lines = extracted
                        else:
                            bname = self.ACTION_BOOK_NAMES.get(bid, f"action_book_{bid}")
                            if not bname.startswith("action_book_"):
                                book_lines[bname] = extracted
                    extracted_1h = self._extract_market_dict(mobj, period='firsthalf')
                    if extracted_1h and bid != '30':
                        bname = self.ACTION_BOOK_NAMES.get(bid, f"action_book_{bid}")
                        if not bname.startswith("action_book_"):
                            book_lines_1h[bname] = extracted_1h

            # Prefer consensus ('15') for top-level backward-compatible fields, else any live book
            cons_extracted = book_lines.get('consensus')
            if cons_extracted is None and book_lines:
                cons_extracted = next(iter(book_lines.values()))
            cons_extracted = cons_extracted or {}

            home_ml = cons_extracted.get('home_money_line')
            away_ml = cons_extracted.get('away_money_line')
            home_sp = cons_extracted.get('home_spread')
            away_sp = cons_extracted.get('away_spread')
            home_sp_odds = cons_extracted.get('home_spread_odds')
            away_sp_odds = cons_extracted.get('away_spread_odds')
            total_line = cons_extracted.get('total_score')
            over_odds = cons_extracted.get('over_odds')
            under_odds = cons_extracted.get('under_odds')

            return {
                'game_id': game.get('id'),
                'start_time': game.get('start_time'),
                'status': game.get('status'),
                'home_team': home.get('full_name') or home.get('display_name'),
                'away_team': away.get('full_name') or away.get('display_name'),

                # prefer v2 consensus if present, else v1
                'home_money_line': home_ml if home_ml is not None else valid_odd.get('ml_home'),
                'away_money_line': away_ml if away_ml is not None else valid_odd.get('ml_away'),
                'home_spread': home_sp if home_sp is not None else valid_odd.get('spread_home'),
                'away_spread': away_sp if away_sp is not None else valid_odd.get('spread_away'),
                'home_spread_odds': home_sp_odds if home_sp_odds is not None else valid_odd.get('spread_home_line'),
                'away_spread_odds': away_sp_odds if away_sp_odds is not None else valid_odd.get('spread_away_line'),
                'total_score': total_line if total_line is not None else valid_odd.get('total'),
                'over_odds': over_odds if over_odds is not None else valid_odd.get('over'),
                'under_odds': under_odds if under_odds is not None else valid_odd.get('under'),
                'book_lines': book_lines,
                'book_lines_1h': book_lines_1h,
                'open_lines': open_lines,
            }
        except Exception:
            return None
