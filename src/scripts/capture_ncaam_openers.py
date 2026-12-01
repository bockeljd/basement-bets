"""Save the first available pregame independent projection for every upcoming slate game."""
from datetime import datetime, timedelta
from psycopg2.extras import Json

from src.database import get_db_connection, _exec
from src.services.ncaam_independent_opener import league_baselines, project
from src.utils.ncaam_season import ET_TZ, season_start_date_for_game
from src.utils.ncaam_slate import SLATE_CTE
from src.utils.team_matcher import TeamMatcher


def capture():
    today = datetime.now(ET_TZ).date()
    matcher = TeamMatcher()
    with get_db_connection() as conn:
        _exec(conn, """CREATE TABLE IF NOT EXISTS ncaam_independent_openers (
            event_id text PRIMARY KEY, captured_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            home_team text NOT NULL, away_team text NOT NULL, start_time timestamptz NOT NULL,
            version text NOT NULL, forecast jsonb NOT NULL, inputs jsonb NOT NULL)""")
        games = _exec(conn, SLATE_CTE + """SELECT id,home_team,away_team,start_time,neutral_site
            FROM dedup_events WHERE start_time>clock_timestamp()
            AND NOT EXISTS (SELECT 1 FROM ncaam_independent_openers o WHERE o.event_id=id)""",
                      (today, today + timedelta(days=7))).fetchall()
        ratings = _exec(conn, """SELECT DISTINCT ON(team_text) team_text,date,adj_off,adj_def,adj_tempo
            FROM bt_team_metrics_daily WHERE date >= %s AND date < %s
            ORDER BY team_text,date DESC,id DESC""", (season_start_date_for_game(today.isoformat()), today.isoformat())).fetchall()
        by_name = {r["team_text"]: dict(r) for r in ratings}
        baseline = league_baselines(by_name.values())
        saved = 0
        for game in games if baseline else []:
            teams = [by_name.get(matcher.find_source_name(game[key], "bt_team_metrics_daily", "team_text"))
                     for key in ("home_team", "away_team")]
            forecast = project(*teams, *baseline, game["neutral_site"])
            if forecast:
                inputs = dict(home=teams[0], away=teams[1], league_efficiency=baseline[0],
                              league_pace=baseline[1], neutral_site=game["neutral_site"])
                saved += _exec(conn, """INSERT INTO ncaam_independent_openers
                    (event_id,home_team,away_team,start_time,version,forecast,inputs)
                    SELECT %s,%s,%s,%s,'1.0',%s,%s WHERE clock_timestamp()<%s
                    ON CONFLICT(event_id) DO NOTHING""",
                    (game["id"],game["home_team"],game["away_team"],game["start_time"],
                     Json(forecast),Json(inputs),game["start_time"])).rowcount
        conn.commit()
        return saved


if __name__ == "__main__":
    from src.services.ncaam_spread_disagreements import capture_disagreements
    print("New independent openers:", capture())
    print("Current spread disagreements:", len(capture_disagreements()))
