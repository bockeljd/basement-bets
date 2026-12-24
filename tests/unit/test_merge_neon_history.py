"""Unit tests for the Jan 1 Neon historical database merge utility."""

from unittest.mock import MagicMock, patch
import pytest

from scripts import merge_neon_history as mnh


def test_merge_tables_parent_before_child_order():
    idx = {t: i for i, t in enumerate(mnh.MERGE_TABLES)}
    assert idx["events"] < idx["game_results"]
    assert idx["events"] < idx["model_predictions"]
    assert idx["events"] < idx["daily_top_picks"]
    assert idx["bets"] < idx["bet_legs"]
    assert idx["bets"] < idx["settlement_events"]
    assert idx["recommended_slates"] < idx["recommended_slate_items"]


def test_compute_shared_columns_and_build_insert_sql():
    src = [("id", "integer"), ("name", "text"), ("old_only", "text")]
    tgt = [("id", "integer"), ("name", "text"), ("new_only", "jsonb")]
    shared = mnh.compute_shared_columns(src, tgt)
    assert shared == [("id", "integer"), ("name", "text")]

    sql = mnh.build_insert_sql("events", ["id", "name"])
    assert sql == 'INSERT INTO public."events" ("id", "name") VALUES %s ON CONFLICT DO NOTHING'

    with pytest.raises(ValueError):
        mnh.build_insert_sql("events; DROP TABLE users", ["id"])


def test_validate_distinct_dsns_blocks_same_database():
    dsn = "postgresql://user:pass@ep-cool-123.neon.tech:5432/neondb"
    with pytest.raises(ValueError, match="itself"):
        mnh.validate_distinct_dsns(dsn, dsn)
    # Different host is allowed
    mnh.validate_distinct_dsns(
        dsn,
        "postgresql://user:pass@ep-other-456.neon.tech:5432/neondb",
    )


def test_merge_databases_dry_run_performs_zero_writes():
    fake_src = MagicMock()
    fake_tgt = MagicMock()

    with patch("psycopg2.connect", side_effect=[fake_src, fake_tgt]), patch.object(
        mnh, "_fetch_table_columns", return_value=[("id", "text"), ("name", "text")]
    ), patch.object(mnh, "_table_count", side_effect=[120, 45]):
        summary = mnh.merge_databases(
            "postgresql://u:p@host-a/db1",
            "postgresql://u:p@host-b/db2",
            tables=["events"],
            dry_run=True,
        )

    assert summary["dry_run"] is True
    assert summary["total_inserted"] == 0
    assert summary["tables"]["events"]["source_rows"] == 120
    assert summary["tables"]["events"]["target_rows"] == 45
    assert summary["tables"]["events"]["status"] == "dry_run"
    fake_tgt.commit.assert_not_called()
