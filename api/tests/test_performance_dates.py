"""
Trade-date resolution for the daily performance cron.
Run: python -m pytest tests/test_performance_dates.py -v
"""
from __future__ import annotations

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from services.performance import resolve_trade_dates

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


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
