"""Recover locked NCAAM leg versions from pre-lock evidence. Default is a dry run."""
import argparse
import json
import os

import psycopg2


def backfill(apply):
    with psycopg2.connect(os.environ["DATABASE_URL"]) as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT id, date_et, locked_at, parlay_json FROM recommended_parlays
            WHERE league='NCAAM' AND kind='ML2' AND locked_at IS NOT NULL
              AND parlay_json IS NOT NULL ORDER BY date_et FOR UPDATE
        """)
        for ticket_id, day, locked, payload in cur.fetchall():
            ticket = json.loads(payload) if isinstance(payload, str) else payload
            changed = False
            for leg in ticket.get("legs", []):
                if leg.get("model_version"):
                    continue
                if leg.get("is_value_underdog"):
                    # This selector reads its fair spread and sigma from the day's board.
                    # A board recomputed after lock cannot establish the source version.
                    cur.execute("""
                        SELECT model_version FROM daily_top_picks
                        WHERE league='NCAAM' AND event_id=%s AND date_et=%s::date
                          AND computed_at<=%s AND model_version IS NOT NULL
                          AND coalesce(context_json->>'fair_spread_home',context_json->>'mu_spread_power') IS NOT NULL
                    """, (leg["event_id"], day, locked))
                    source = "pre-lock underdog model inputs"
                else:
                    cur.execute("""
                        SELECT DISTINCT model_version FROM ncaam_ev_quote_history
                        WHERE event_id=%s AND market=%s AND side=%s AND line=%s
                          AND win_prob=%s AND observed_at<=%s AND quote_at<=%s
                    """, (leg["event_id"], leg["market_type"], leg["side"], leg.get("market_line"),
                          leg["win_prob"], locked, locked))
                    source = "pre-lock line and cover probability"
                versions = {r[0] for r in cur.fetchall()}
                if len(versions) == 1 and all(versions):
                    leg["model_version"] = versions.pop()
                    leg["model_version_source"] = source
                    changed = True
                print(day, leg["team_pick"], leg.get("model_version", "unverified"))
            if apply and changed:
                cur.execute("UPDATE recommended_parlays SET parlay_json=%s WHERE id=%s",
                            (json.dumps(ticket), ticket_id))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    backfill(parser.parse_args().apply)
