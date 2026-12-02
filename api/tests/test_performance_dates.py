"""
Trade-date resolution for the daily performance cron.
Run: python -m pytest tests/test_performance_dates.py -v
"""
from __future__ import annotations

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from services.performance import (
    resolve_trade_dates, portfolio_id_for_date, rechain_cumulative, session_cutoff_date,
)

# Thanksgiving week 2026: no session on Thu 11-26, weekend 11-28/29.
SESSIONS = ["2026-11-23", "2026-11-24", "2026-11-25", "2026-11-27", "2026-11-30"]


def test_late_run_after_midnight_records_prior_session():
    # Monday's cron firing at 5 AM Tuesday: the latest completed session is
    # still Monday, so that is what gets recorded — not Tuesday's date.
    assert resolve_trade_dates(SESSIONS, last_recorded="2026-11-27") == ["2026-11-30"]


def test_missed_sessions_are_backfilled_oldest_first():
    assert resolve_trade_dates(SESSIONS, last_recorded="2026-11-24") == [
        "2026-11-25", "2026-11-27", "2026-11-30",
    ]


def test_holiday_produces_no_row():
    # Run on Thanksgiving: sessions end at Wednesday, already recorded → refresh only.
    assert resolve_trade_dates(SESSIONS[:3], last_recorded="2026-11-25") == ["2026-11-25"]


def test_rerun_refreshes_latest_session():
    assert resolve_trade_dates(SESSIONS, last_recorded="2026-11-30") == ["2026-11-30"]


def test_portfolio_set_live_today_is_skipped():
    assert resolve_trade_dates(SESSIONS, last_recorded=None, live_since="2026-11-30") == []
    # ...including a row left over for that same date.
    assert resolve_trade_dates(SESSIONS, last_recorded="2026-11-30", live_since="2026-11-30") == []


def test_new_portfolio_starts_the_session_after_live_since():
    assert resolve_trade_dates(SESSIONS, last_recorded=None, live_since="2026-11-25") == [
        "2026-11-27", "2026-11-30",
    ]


def test_no_history_records_latest_only():
    assert resolve_trade_dates(SESSIONS) == ["2026-11-30"]


def test_no_sessions():
    assert resolve_trade_dates([], last_recorded="2026-11-27") == []


def test_stale_future_dated_row_does_not_record():
    # A row dated after the latest session (written by the old wall-clock logic).
    assert resolve_trade_dates(SESSIONS, last_recorded="2026-12-01") == []


def test_backfill_uses_portfolio_live_on_that_date():
    old, new = {"live_portfolio_id": "old"}, {"live_portfolio_id": "new"}
    # Gap inside one portfolio's run.
    assert portfolio_id_for_date("2026-08-27", old, old, "2026-06-05") == "old"
    # Gap at a switch: new portfolio went live before the gap → it owns the day.
    assert portfolio_id_for_date("2026-11-23", old, new, "2026-11-21") == "new"
    # ...went live on the gap day itself → tracking starts next session, old owns it.
    assert portfolio_id_for_date("2026-11-23", old, new, "2026-11-23") == "old"
    # Unknown live date → later row's portfolio.
    assert portfolio_id_for_date("2026-11-23", old, new, None) == "new"
    # Before the first row ever recorded.
    assert portfolio_id_for_date("2026-06-05", None, new, "2026-06-05") == "new"
    # Head of the record → caller falls back to the current live portfolio.
    assert portfolio_id_for_date("2026-12-02", new, None, None) is None


def test_cumulative_chains_across_portfolio_resets():
    rows = [
        {"date": "d1", "portfolio_return": 0.01,  "cumulative_return": 101.0},   # already right
        {"date": "d2", "portfolio_return": -0.02, "cumulative_return": 98.0},    # reset to 100 → stale
        {"date": "d3", "portfolio_return": 0.0,   "cumulative_return": 98.0},    # holiday row
        {"date": "d4", "portfolio_return": None,  "cumulative_return": None},
    ]
    assert rechain_cumulative(rows) == [("d2", 98.98), ("d3", 98.98), ("d4", 98.98)]
    assert rechain_cumulative([]) == []


def test_session_in_progress_is_not_complete():
    from datetime import datetime
    assert session_cutoff_date(datetime(2026, 12, 2, 12, 12)) == "2026-12-01"   # midday run
    assert session_cutoff_date(datetime(2026, 12, 2, 16, 59)) == "2026-12-01"
    assert session_cutoff_date(datetime(2026, 12, 2, 17, 0))  == "2026-12-02"   # on-time cron
    assert session_cutoff_date(datetime(2026, 12, 1, 5, 21))  == "2026-11-30"   # late overnight run


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
