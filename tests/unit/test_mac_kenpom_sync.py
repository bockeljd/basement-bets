"""Unit tests for Mac local KenPom full-bundle sync script."""

import json
import os
import subprocess
import sys
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault("REQUIRE_DATABASE", "0")

from scripts import mac_kenpom_daily_sync as kp_sync


def test_html_table_to_tsv_extracts_ratings_table_and_limits_rows():
    html = """
    <html><body>
      <table><tr><td>Nav</td></tr></table>
      <table id="ratings-table">
        <thead><tr><th>Rk</th><th>Team</th><th>AdjEM</th></tr></thead>
        <tbody>
          <tr><td>1</td><td>Duke</td><td>+31.2</td></tr>
          <tr><td>2</td><td>Houston</td><td>+29.8</td></tr>
          <tr><td>3</td><td>Auburn</td><td>+28.4</td></tr>
        </tbody>
      </table>
    </body></html>
    """
    tsv = kp_sync._html_table_to_tsv(html, max_rows=2)
    lines = tsv.splitlines()
    assert lines[0] == "Rk\tTeam\tAdjEM"
    assert len(lines) == 3
    assert "Duke\t+31.2" in lines[1]
    assert "Auburn" not in tsv


def test_build_kenpom_bundle_from_session_collects_all_endpoints():
    table_html = (
        "<table id='ratings-table'>"
        "<thead><tr><th>Rk</th><th>Team</th><th>AdjEM</th></tr></thead><tbody>"
        + "".join(f"<tr><td>{i}</td><td>Team {i}</td><td>+10.0</td></tr>" for i in range(1, 13))
        + "</tbody></table>"
    )
    sess = MagicMock()
    with patch.object(kp_sync, "fetch_html", return_value=table_html) as mock_fetch:
        bundle = kp_sync.build_kenpom_bundle_from_session(sess, sleep_s=0.0)

    assert bundle["_kp_bundle"] == 1
    expected_keys = {"ratings", "stats", "height", "hca", "playerstats", "refs", "fanmatch"}
    assert expected_keys.issubset(bundle.keys())
    assert all(len(str(bundle[k]).splitlines()) >= 11 for k in expected_keys)
    assert mock_fetch.call_count == 7


def test_upload_bundle_to_api_posts_payload_and_handles_403():
    ok_resp = MagicMock()
    ok_resp.status_code = 200
    ok_resp.json.return_value = {"status": "ok", "teams": 364}
    with patch.object(kp_sync.requests, "post", return_value=ok_resp) as mock_post:
        res = kp_sync.upload_bundle_to_api('{"_kp_bundle":1}', app_url="https://example.app/", basement_password="secret")
    assert res == {"status": "ok", "teams": 364}
    _, kwargs = mock_post.call_args
    assert kwargs["headers"]["X-BASEMENT-KEY"] == "secret"
    assert json.loads(kwargs["json"]["csv_text"]) == {"_kp_bundle": 1}

    forbidden = MagicMock()
    forbidden.status_code = 403
    with patch.object(kp_sync.requests, "post", return_value=forbidden):
        with pytest.raises(RuntimeError, match="403 Forbidden"):
            kp_sync.upload_bundle_to_api('{"_kp_bundle":1}', app_url="https://example.app")


def test_run_mac_sync_dry_run_and_short_table_error():
    small_bundle = {"_kp_bundle": 1, "ratings": "Rk\tTeam\n1\tDuke"}
    with patch.object(kp_sync, "_session", return_value=MagicMock()), patch.object(
        kp_sync, "build_kenpom_bundle_from_session", return_value=small_bundle
    ):
        with pytest.raises(RuntimeError, match="Could not fetch KenPom ratings table"):
            kp_sync.run_mac_sync(dry_run=True)

    full_ratings = "Rk\tTeam\n" + "\n".join(f"{i}\tTeam {i}" for i in range(1, 20))
    ok_bundle = {
        "_kp_bundle": 1,
        "ratings": full_ratings,
        "stats": "",
        "height": "",
        "hca": "",
        "playerstats": "",
        "refs": "",
        "fanmatch": "",
    }
    with patch.object(kp_sync, "_session", return_value=MagicMock()), patch.object(
        kp_sync, "build_kenpom_bundle_from_session", return_value=ok_bundle
    ):
        res = kp_sync.run_mac_sync(dry_run=True)
    assert res["status"] == "dry_run"
    assert res["summary"]["ratings"] == 20


def test_mac_sync_cli_check_without_database_url():
    env = {k: v for k, v in os.environ.items() if k not in ("DATABASE_URL", "POSTGRES_URL", "POSTGRES_PRISMA_URL", "REQUIRE_DATABASE")}
    proc = subprocess.run(
        [sys.executable, "scripts/mac_kenpom_daily_sync.py", "--check"],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    payload = json.loads(proc.stdout)
    assert payload["has_cloudscraper"] is True
    assert "app_url" in payload


def test_kenpom_login_posts_to_handlers_login_handler_with_submit():
    from src.scripts import ingest_kenpom

    homepage_html = """
    <html><body>
      <form id="login" action="handlers/login_handler.php" method="post">
        <input type="email" name="email" />
        <input type="password" name="password" />
        <input type="submit" name="submit" value="Login!" />
        <input type="checkbox" name="remember" />
      </form>
    </body></html>
    """
    logged_in_html = '<html><body><a href="/handlers/logout_handler.php">Logout</a></body></html>'

    get_resp = MagicMock(status_code=200, url="https://kenpom.com/", text=homepage_html)
    post_resp = MagicMock(status_code=200, url="https://kenpom.com/", text=logged_in_html)

    sess = MagicMock()
    sess.cookies = {"PHPSESSID": "abc123"}
    sess.get.return_value = get_resp
    sess.post.return_value = post_resp

    with patch.object(ingest_kenpom.time, "sleep"):
        ok = ingest_kenpom._login_with_credentials(sess, "user@example.com", "secret-pw")

    assert ok is True
    post_url, kwargs = sess.post.call_args[0][0], sess.post.call_args[1]
    assert post_url == "https://kenpom.com/handlers/login_handler.php"
    assert kwargs["data"]["email"] == "user@example.com"
    assert kwargs["data"]["password"] == "secret-pw"
    assert kwargs["data"]["submit"] == "Login!"
    assert kwargs["data"]["remember"] == "1"

    # Success when handlers/login_handler.php renders HTTP 200 meta/JS redirect with PHPSESSID set
    meta_resp = MagicMock(
        status_code=200,
        url="https://kenpom.com/handlers/login_handler.php",
        text='<html><head><meta http-equiv="refresh" content="0;url=/"></head></html>',
    )
    sess.post.return_value = meta_resp
    with patch.object(ingest_kenpom.time, "sleep"):
        assert ingest_kenpom._login_with_credentials(sess, "user@example.com", "secret-pw") is True

    # Failed login (still has login form, no logout link) returns False even with status 200
    fail_resp = MagicMock(status_code=200, url="https://kenpom.com/user.php", text=homepage_html)
    sess.post.return_value = fail_resp
    with patch.object(ingest_kenpom.time, "sleep"):
        ok_fail = ingest_kenpom._login_with_credentials(sess, "user@example.com", "bad-pw")
    assert ok_fail is False


def test_build_kenpom_bundle_stops_fallback_on_429_or_login_gate():
    sess = MagicMock()
    calls = []

    def fake_fetch(s, path):
        calls.append(path)
        if path == "/":
            return "<table id='ratings-table'><thead><tr><th>Rk</th><th>Team</th></tr></thead><tbody>" + "".join(
                f"<tr><td>{i}</td><td>T{i}</td></tr>" for i in range(1, 13)
            ) + "</tbody></table>"
        if path == "/hca.php":
            raise RuntimeError("429 Client Error: Too Many Requests")
        return '<html><form id="login"></form><a href="register-kenpom.php">Register</a></html>'

    with patch.object(kp_sync, "fetch_html", side_effect=fake_fetch):
        bundle = kp_sync.build_kenpom_bundle_from_session(sess, sleep_s=0.0)

    assert len(bundle["ratings"].splitlines()) == 13
    assert "/home.php" not in calls
    assert "/refs.php" not in calls
    assert bundle["hca"] == ""
    assert bundle["refs"] == ""


def test_parse_kenpom_refs_handles_live_officials_tsv_format():
    from src.scripts.ingest_kenpom import parse_kenpom_refs_text

    tsv = (
        "\tName FAA\tRating\tGms\tLast Game\tLast Game Rank\tLast Game Rank\n"
        "\tName FAA\tRating\tGms\tLast Game\n"
        "1\tPaul Szelc\t9.66\t9\tFri 11/13\t10 Virginia 87, 62 Maryland 83\tbox · win prob\n"
        "2\tTony Padilla\t8.65\t11\tFri 11/13\t12 Arizona 80, 21 Auburn 69\tbox · win prob\n"
    )
    parsed = parse_kenpom_refs_text(tsv)
    assert [r["ref_name"] for r in parsed] == ["Paul Szelc", "Tony Padilla"]

    # Also verify copy-pasted variant where leading tab was trimmed
    trimmed = "\n".join(line.lstrip("\t") for line in tsv.splitlines())
    parsed_trimmed = parse_kenpom_refs_text(trimmed)
    assert [r["ref_name"] for r in parsed_trimmed] == ["Paul Szelc", "Tony Padilla"]


def test_multi_tbody_kenpom_ratings_table_extracts_all_teams():
    from src.scripts.ingest_kenpom import parse_kenpom_html_text
    from src.services.kenpom_scraper import KenPomScraper

    thead_block = (
        "<thead><tr>"
        "<th>Rk</th><th>Team</th><th>Conf</th><th>W-L</th>"
        "<th>NetRtg</th><th>ORtg</th><th></th><th>DRtg</th><th></th><th>AdjT</th>"
        "</tr></thead>"
    )
    tbody1 = "<tbody>" + "".join(
        f"<tr><td>{i}</td><td><a>School{i}</a></td><td>ACC</td><td>10-1</td>"
        f"<td>+20.0</td><td>115.0</td><td>5</td><td>95.0</td><td>10</td><td>68.0</td></tr>"
        for i in range(1, 41)
    ) + "</tbody>"
    tbody2 = "<tbody>" + "".join(
        f"<tr><td>{i}</td><td><a>School{i}</a></td><td>SEC</td><td>8-3</td>"
        f"<td>+10.0</td><td>110.0</td><td>40</td><td>100.0</td><td>50</td><td>67.0</td></tr>"
        for i in range(41, 86)
    ) + "</tbody>"
    html = f"<html><body><table id='ratings-table'>{thead_block}{tbody1}{thead_block}{tbody2}</table></body></html>"

    # 1. Mac sync TSV extractor keeps one header and all 85 rows
    tsv = kp_sync._html_table_to_tsv(html)
    tsv_lines = tsv.splitlines()
    assert len(tsv_lines) == 86
    assert "School1\t" in tsv_lines[1]
    assert "School41\t" in tsv_lines[41]
    assert "School85\t" in tsv_lines[85]

    # 2. Backend HTML parser parses all 85 teams across multiple tbody sections
    parsed = parse_kenpom_html_text(html)
    assert len(parsed) == 85
    assert parsed[0]["team_name"] == "School1"
    assert parsed[40]["team_name"] == "School41"
    assert parsed[84]["team_name"] == "School85"

    # 3. Legacy KenPomScraper parses all 85 teams across multiple tbody sections
    scraper = KenPomScraper()
    resp = MagicMock(status_code=200, text=html)
    resp.raise_for_status.return_value = None
    with patch.object(scraper.session, "get", return_value=resp):
        scraped = scraper.scrape_homepage_rankings()
    assert len(scraped) == 85
    assert scraped[-1]["team"] == "School85"


def test_kenpom_ingest_marks_partial_table_stale_and_full_table_ok(monkeypatch):
    from src.scripts import ingest_kenpom as ik
    from src.scripts import update_data_health as udh

    recorded_health = []
    monkeypatch.setattr(ik, "ensure_tables", lambda: None)
    monkeypatch.setattr(ik, "upsert_daily", lambda table, asof, rows, keys: len(rows))
    monkeypatch.setattr(
        udh,
        "upsert",
        lambda source, status, row_count=None, notes=None: recorded_health.append(
            {"source": source, "status": status, "row_count": row_count, "notes": notes}
        ),
    )

    def _make_tsv(n_teams: int) -> str:
        header = "Rk\tTeam\tConf\tW-L\tNetRtg\tORtg\tDRtg\tAdjT"
        rows = [
            f"{i}\tSchool{i}\tACC\t10-1\t+{30.0 - i * 0.05:.2f}\t115.0\t95.0\t68.0"
            for i in range(1, n_teams + 1)
        ]
        return "\n".join([header] + rows)

    # Partial CSV (40 teams) -> HTTP status ok, data_health status stale, partial=True
    res_partial_csv = ik.ingest_kenpom_csv(_make_tsv(40), asof_date="2026-12-05")
    assert res_partial_csv["status"] == "ok"
    assert res_partial_csv["rows"] == 40
    assert res_partial_csv["partial"] is True
    assert any("300+" in w for w in res_partial_csv["warnings"])
    assert recorded_health[-1]["status"] == "stale"
    assert recorded_health[-1]["row_count"] == 40

    # Partial Bundle (40 teams) -> data_health status stale, partial=True
    res_partial_bundle = ik.ingest_kenpom_bundle(
        {"_kp_bundle": 1, "ratings": _make_tsv(40)}, asof_date="2026-12-05"
    )
    assert res_partial_bundle["partial"] is True
    assert any("300+" in w for w in res_partial_bundle["warnings"])
    assert recorded_health[-1]["status"] == "stale"

    # Full CSV (310 teams) -> data_health status ok, partial=False
    res_full_csv = ik.ingest_kenpom_csv(_make_tsv(310), asof_date="2026-12-05")
    assert res_full_csv["partial"] is False
    assert res_full_csv["warnings"] == []
    assert recorded_health[-1]["status"] == "ok"
    assert recorded_health[-1]["row_count"] == 310

    # Full Bundle (310 teams) -> data_health status ok, partial=False
    res_full_bundle = ik.ingest_kenpom_bundle(
        {"_kp_bundle": 1, "ratings": _make_tsv(310)}, asof_date="2026-12-05"
    )
    assert res_full_bundle["partial"] is False
    assert res_full_bundle["warnings"] == []
    assert recorded_health[-1]["status"] == "ok"
    assert recorded_health[-1]["row_count"] == 310

    # Supplemental diagnostics (_kp_meta) propagate to warnings and data_health notes when extras are 0
    res_meta = ik.ingest_kenpom_bundle(
        {
            "_kp_bundle": 1,
            "_kp_meta": {
                "stats": "login_required",
                "height": "http_429",
                "hca": "empty_table",
                "playerstats": "login_required",
                "refs": "login_required",
                "fanmatch": "ok:0",
            },
            "ratings": _make_tsv(310),
        },
        asof_date="2026-12-06",
    )
    assert any("stats: login_required" in w for w in res_meta["warnings"])
    assert any("height: http_429" in w for w in res_meta["warnings"])
    assert "stats: login_required" in (recorded_health[-1]["notes"] or "")


def test_team_matcher_unifies_saint_and_st_leading_and_mount_tokens():
    from src.utils.team_matcher import TeamMatcher

    key = ("kenpom_team_ratings_daily", "team_name")
    old_cache = TeamMatcher._source_names_cache.get(key)
    try:
        TeamMatcher._source_names_cache[key] = [
            "Saint Peter's",
            "St. John's",
            "Mount St. Mary's",
            "Kent St.",
            "St. Thomas",
        ]
        m = TeamMatcher()
        assert m.find_source_name("St. Peter's Peacocks", *key) == "Saint Peter's"
        assert m.find_source_name("Saint Peter's Peacocks", *key) == "Saint Peter's"
        assert m.find_source_name("St. John's Red Storm", *key) == "St. John's"
        assert m.find_source_name("Mount Saint Mary's Mountaineers", *key) == "Mount St. Mary's"
        assert m.find_source_name("Mount St. Mary's Mountaineers", *key) == "Mount St. Mary's"
        assert m.find_source_name("Kent State Golden Flashes", *key) == "Kent St."
        assert m.find_source_name("St. Thomas MN Tommies", *key) == "St. Thomas"
        assert m.normalize("Kent St.") == "kent state"
    finally:
        if old_cache is None:
            TeamMatcher._source_names_cache.pop(key, None)
        else:
            TeamMatcher._source_names_cache[key] = old_cache


def test_build_kenpom_bundle_circuit_breaks_after_two_consecutive_429s():
    sess = MagicMock()
    calls = []

    def fake_fetch(s, path):
        calls.append(path)
        if path == "/":
            return "<table id='ratings-table'><thead><tr><th>Rk</th><th>Team</th></tr></thead><tbody>" + "".join(
                f"<tr><td>{i}</td><td>T{i}</td></tr>" for i in range(1, 13)
            ) + "</tbody></table>"
        raise RuntimeError("429 Client Error: Too Many Requests")

    with patch.object(kp_sync, "fetch_html", side_effect=fake_fetch):
        bundle = kp_sync.build_kenpom_bundle_from_session(sess, sleep_s=0.0)

    assert len(bundle["ratings"].splitlines()) == 13
    # Stops after stats (429) and height (429), without hitting hca/playerstats/refs/fanmatch
    assert calls == ["/", "/stats.php", "/height.php"]
    assert bundle["stats"] == ""
    assert bundle["height"] == ""
    assert bundle["hca"] == ""
    assert bundle["playerstats"] == ""
    assert bundle["refs"] == ""
    assert bundle["fanmatch"] == ""


def test_ingest_kenpom_bundle_bonus_only_preserves_row_count(monkeypatch):
    import src.scripts.ingest_kenpom as ik
    import src.scripts.update_data_health as udh

    recorded_health = []
    monkeypatch.setattr(ik, "ensure_tables", lambda: None)
    monkeypatch.setattr(ik, "upsert_daily", lambda tbl, asof, rows, keys: len(rows))
    monkeypatch.setattr(
        udh,
        "upsert",
        lambda source, status, row_count=None, notes=None: recorded_health.append(
            {"source": source, "status": status, "row_count": row_count, "notes": notes}
        ),
    )

    hca_tsv = "Team\tHCA\nDuke\t3.8\nKansas\t4.1\n"
    res = ik.ingest_kenpom_bundle({"_kp_bundle": 1, "hca": hca_tsv}, asof_date="2026-12-06")
    assert res["datasets_synced"]["home_court"] == 2
    assert res["datasets_synced"]["ratings"] == 0
    assert recorded_health[-1]["status"] == "ok"
    assert recorded_health[-1]["row_count"] is None
    assert "Imported bonus tables (2026-12-06)" in (recorded_health[-1]["notes"] or "")


def test_build_kenpom_bundle_extracts_valid_table_even_if_register_link_present():
    sess = MagicMock()

    def fake_fetch(s, path):
        if path == "/":
            return "<table id='ratings-table'><thead><tr><th>Rk</th><th>Team</th></tr></thead><tbody>" + "".join(
                f"<tr><td>{i}</td><td>T{i}</td></tr>" for i in range(1, 13)
            ) + "</tbody></table>"
        if path == "/stats.php":
            return (
                "<html><body><nav><a href='register-kenpom.php'>Renew Subscription</a></nav>"
                "<table><thead><tr><th>Team</th><th>eFG%</th></tr></thead><tbody>"
                + "".join(f"<tr><td>T{i}</td><td>54.{i}</td></tr>" for i in range(1, 5))
                + "</tbody></table></body></html>"
            )
        return '<html><form id="login"></form><a href="register-kenpom.php">Register</a></html>'

    with patch.object(kp_sync, "fetch_html", side_effect=fake_fetch):
        bundle = kp_sync.build_kenpom_bundle_from_session(sess, sleep_s=0.0)

    assert len(bundle["ratings"].splitlines()) == 13
    assert len(bundle["stats"].splitlines()) == 5
    assert "eFG%" in bundle["stats"]
    assert bundle["height"] == ""


def test_run_mac_sync_skip_if_recent_minutes(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone

    stamp_file = tmp_path / ".basement_bets_kenpom_last_sync"
    monkeypatch.setattr(kp_sync, "LAST_SYNC_STAMP_PATH", stamp_file)

    full_ratings = "Rk\tTeam\n" + "\n".join(f"{i}\tTeam {i}" for i in range(1, 20))
    ok_bundle = {
        "_kp_bundle": 1,
        "ratings": full_ratings,
        "stats": "",
        "height": "",
        "hca": "",
        "playerstats": "",
        "refs": "",
        "fanmatch": "",
    }

    # Fresh stamp -> skipped when skip_if_recent_minutes > 0
    fresh_ts = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
    stamp_file.write_text(fresh_ts, encoding="utf-8")
    with patch.object(kp_sync, "_session") as mock_sess:
        res_skip = kp_sync.run_mac_sync(skip_if_recent_minutes=180)
    assert res_skip["status"] == "skipped_recent"
    mock_sess.assert_not_called()

    # Fresh stamp -> still runs when skip_if_recent_minutes == 0 (manual run)
    with patch.object(kp_sync, "_session", return_value=MagicMock()), patch.object(
        kp_sync, "build_kenpom_bundle_from_session", return_value=ok_bundle
    ), patch.object(
        kp_sync, "fetch_torvik_bundle_data", return_value={}
    ), patch.object(
        kp_sync, "upload_bundle_to_api", return_value={"status": "ok"}
    ) as mock_upload, patch.dict(
        os.environ, {"BASEMENT_BETS_URL": "https://example.app", "SYNC_LOCAL_DB": "0"}, clear=False
    ):
        res_manual = kp_sync.run_mac_sync(skip_if_recent_minutes=0)
    assert res_manual["api"] == {"status": "ok"}
    assert mock_upload.call_count == 1

    # Old stamp -> runs when skip_if_recent_minutes > 0 and refreshes stamp
    old_ts = (datetime.now(timezone.utc) - timedelta(minutes=240)).isoformat()
    stamp_file.write_text(old_ts, encoding="utf-8")
    with patch.object(kp_sync, "_session", return_value=MagicMock()), patch.object(
        kp_sync, "build_kenpom_bundle_from_session", return_value=ok_bundle
    ), patch.object(
        kp_sync, "fetch_torvik_bundle_data", return_value={}
    ), patch.object(
        kp_sync, "upload_bundle_to_api", return_value={"status": "ok"}
    ) as mock_upload, patch.dict(
        os.environ, {"BASEMENT_BETS_URL": "https://example.app", "SYNC_LOCAL_DB": "0"}, clear=False
    ):
        res_old = kp_sync.run_mac_sync(skip_if_recent_minutes=180)
    assert res_old["api"] == {"status": "ok"}
    assert mock_upload.call_count == 1
    assert stamp_file.read_text(encoding="utf-8").strip() != old_ts


def test_run_mac_sync_retries_transient_network_errors_but_not_403(tmp_path, monkeypatch):
    import requests as req_mod

    stamp_file = tmp_path / ".basement_bets_kenpom_last_sync"
    monkeypatch.setattr(kp_sync, "LAST_SYNC_STAMP_PATH", stamp_file)

    full_ratings = "Rk\tTeam\n" + "\n".join(f"{i}\tTeam {i}" for i in range(1, 20))
    ok_bundle = {
        "_kp_bundle": 1,
        "ratings": full_ratings,
        "stats": "",
        "height": "",
        "hca": "",
        "playerstats": "",
        "refs": "",
        "fanmatch": "",
    }

    # Transient ConnectionError retries and succeeds on 2nd attempt
    with patch.object(
        kp_sync,
        "_session",
        side_effect=[req_mod.ConnectionError("network down"), MagicMock()],
    ) as mock_sess, patch.object(
        kp_sync, "build_kenpom_bundle_from_session", return_value=ok_bundle
    ), patch.object(
        kp_sync, "fetch_torvik_bundle_data", return_value={}
    ), patch.object(
        kp_sync, "upload_bundle_to_api", return_value={"status": "ok"}
    ), patch.dict(
        os.environ, {"BASEMENT_BETS_URL": "https://example.app", "SYNC_LOCAL_DB": "0"}, clear=False
    ):
        res = kp_sync.run_mac_sync(max_attempts=3, retry_sleep_s=0.0)
    assert res["api"] == {"status": "ok"}
    assert mock_sess.call_count == 2
    assert stamp_file.exists()

    # 403 RuntimeError does NOT retry
    with patch.object(kp_sync, "_session", return_value=MagicMock()), patch.object(
        kp_sync, "build_kenpom_bundle_from_session", return_value=ok_bundle
    ), patch.object(
        kp_sync, "fetch_torvik_bundle_data", return_value={}
    ), patch.object(
        kp_sync, "upload_bundle_to_api", side_effect=RuntimeError("Basement Bets API returned 403 Forbidden.")
    ) as mock_upload, patch.dict(
        os.environ, {"BASEMENT_BETS_URL": "https://example.app", "SYNC_LOCAL_DB": "0"}, clear=False
    ):
        with pytest.raises(RuntimeError, match="403 Forbidden"):
            kp_sync.run_mac_sync(max_attempts=3, retry_sleep_s=0.0)
    assert mock_upload.call_count == 1
