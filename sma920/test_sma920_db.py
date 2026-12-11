"""Database checks. Skipped unless TEST_DATABASE_URL points at a disposable Postgres."""
import os

import pytest

import sma920_db

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")


def rows(n=3):
    return [{"ticker": f"T{i}", "action": "BUY" if i == 0 else "SKIP", "reason": "x", "shares": 5,
             "close": 10.0, "sma9": 9.0, "sma20": 8.0, "sma9_prev": 7.0, "sma20_prev": 8.0,
             "atr14": 0.5, "adv20": 1e7} for i in range(n)]


def test_rerun_replaces_instead_of_duplicating():
    with sma920_db.connect(URL) as conn:
        conn.execute("DROP TABLE IF EXISTS sma920_decisions, sma920_runs CASCADE")
        a = sma920_db.save_run(conn, run_kind="signal", source="SIMULATED", signal_date="2026-12-10",
                               dry_run=True, watchlist_size=3, rows=rows())
        b = sma920_db.save_run(conn, run_kind="signal", source="SIMULATED", signal_date="2026-12-10",
                               dry_run=True, watchlist_size=3, rows=rows())
        assert a != b
        assert conn.execute("SELECT count(*) FROM sma920_runs").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM sma920_decisions").fetchone()[0] == 3
        assert conn.execute("SELECT buys, skips FROM sma920_runs").fetchone() == (1, 2)


def test_bad_action_is_rejected_and_nothing_is_saved():
    bad = rows() + [{"ticker": "BAD", "action": "WHAT", "reason": "x"}]
    with sma920_db.connect(URL) as conn:
        conn.execute("DROP TABLE IF EXISTS sma920_decisions, sma920_runs CASCADE")
        conn.commit()
        sma920_db.save_run(conn, run_kind="signal", source="SIMULATED", signal_date="2026-12-10",
                           dry_run=True, watchlist_size=3, rows=rows())      # a good run already stored
        conn.commit()
        with pytest.raises(Exception):
            sma920_db.save_run(conn, run_kind="signal", source="SIMULATED", signal_date="2026-12-11",
                               dry_run=True, watchlist_size=4, rows=bad)
        conn.rollback()
        # the failed day left no run row and the earlier good run is untouched
        assert conn.execute("SELECT count(*) FROM sma920_runs").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM sma920_runs WHERE signal_date='2026-12-11'").fetchone()[0] == 0
