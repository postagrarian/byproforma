from __future__ import annotations

from services.mandy.store_backends.analytics import (
    aggregate_competitors,
    aggregate_insights,
    aggregate_report_pdfs,
    aggregate_summary_from_rows,
)
from services.mandy.store_backends.sqlite_backend import SqliteBackend
from services.mandy.store_backends.supabase_backend import SupabaseBackend

__all__ = [
    "SqliteBackend",
    "SupabaseBackend",
    "aggregate_competitors",
    "aggregate_insights",
    "aggregate_report_pdfs",
    "aggregate_summary_from_rows",
]
