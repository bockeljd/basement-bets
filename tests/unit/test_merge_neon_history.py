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


def test_surrogate_id_tables_omit_id_while_bets_preserves_id():
    cols = [("id", "integer"), ("event_id", "text"), ("home_score", "integer")]
    for tbl in mnh.SURROGATE_ID_TABLES:
        shared = mnh.compute_shared_columns(cols, cols, drop_cols=("id",) if tbl in mnh.SURROGATE_ID_TABLES else ())
        col_names = [c for c, _ in shared]
        assert "id" not in col_names
        assert col_names == ["event_id", "home_score"]

    bet_cols = [("id", "integer"), ("stake", "numeric")]
    shared_bets = mnh.compute_shared_columns(
        bet_cols,
        bet_cols,
        drop_cols=("id",) if "bets" in mnh.SURROGATE_ID_TABLES else (),
    )
    assert [c for c, _ in shared_bets] == ["id", "stake"]


def test_backfill_prediction_key_for_legacy_null_rows():
    cols = ["id", "event_id", "prediction_key", "outcome"]
    null_row = ("fall_pred_1", "fall_evt_1", None, "WON")
    empty_row = ("fall_pred_2", "fall_evt_2", "   ", "LOST")
    valid_row = ("pred_3", "evt_3", "real_key_3", "WON")

    assert mnh.backfill_prediction_key(null_row, cols) == (
        "fall_pred_1",
        "fall_evt_1",
        "legacy:fall_pred_1",
        "WON",
    )
    assert mnh.backfill_prediction_key(empty_row, cols) == (
        "fall_pred_2",
        "fall_evt_2",
        "legacy:fall_pred_2",
        "LOST",
    )
    assert mnh.backfill_prediction_key(valid_row, cols) == valid_row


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
