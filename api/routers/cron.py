from fastapi import APIRouter, Header, HTTPException
import os, asyncio
from concurrent.futures import ThreadPoolExecutor
from services.pipeline import run_pipeline_sync
from db.supabase import get_configured_slots

router = APIRouter()

_executor = ThreadPoolExecutor(max_workers=5)

@router.post("/refresh")
async def cron_refresh(authorization: str = Header(None)):
    secret = os.getenv("CRON_SECRET", "")
    if authorization != f"Bearer {secret}":
        raise HTTPException(status_code=401, detail="Unauthorized")

    slots = await get_configured_slots()
    if not slots:
        return {"message": "No slots configured", "ran": []}

    loop = asyncio.get_event_loop()
    results = await asyncio.gather(
        *[loop.run_in_executor(_executor, run_pipeline_sync, s) for s in slots],
        return_exceptions=True,
    )

    ran = [
        {"slot": s, "status": "error", "detail": str(r)} if isinstance(r, Exception)
        else {"slot": s, "status": "ok"}
        for s, r in zip(slots, results)
    ]
    return {"message": "Cron refresh complete", "ran": ran}


@router.post("/refresh-regime")
async def refresh_regime(authorization: str = Header(None)):
    """Refresh the regime cache from FRED and save to Supabase."""
    secret = os.getenv("CRON_SECRET", "")
    if authorization != f"Bearer {secret}":
        raise HTTPException(status_code=401, detail="Unauthorized")
    from services.regime import build_regime_payload
    from db.supabase import get_client
    try:
        payload = build_regime_payload()
    except Exception as e:
        print(f"[regime] build_regime_payload failed: {e}")
        raise HTTPException(status_code=500, detail=f"Regime build failed: {e}")
    sb = get_client()
    try:
        sb.table("regime_cache").upsert({"id": 1, "payload": payload, "updated_at": "now()"}).execute()
    except Exception as e:
        print(f"[regime] Cache write failed: {e}")
        raise HTTPException(status_code=500, detail=f"Regime computed but cache write failed: {e}")
    return {"message": f"Regime updated: {payload['regime']}", "updated_at": payload["updatedAt"]}


@router.post("/daily-performance")
async def daily_performance(
    authorization: str = Header(None),
    trade_date: str | None = None,
):
    """
    Weekday end-of-day cron — calculates Live Portfolio daily performance
    vs VOO and the Foundational ETF, stores results in portfolio_performance.

    The trade date is the latest completed session per FMP, not the wall-clock
    date — the scheduler can fire this after midnight ET. Any sessions missed
    since the last recorded row are recorded too, oldest first.

    trade_date: optional YYYY-MM-DD override for backfilling past days.
    When provided, the live_since same-day guard is skipped so inception
    day can be replayed. A date inside the recorded history is computed with
    the portfolio that was live then. After every run the cumulative index is
    re-derived as the running product of all recorded daily returns.
    """
    secret = os.getenv("CRON_SECRET", "")
    if authorization != f"Bearer {secret}":
        raise HTTPException(status_code=401, detail="Unauthorized")

    from db.supabase import get_client
    from services.performance import compute_daily_performance

    sb = get_client()

    # Get the live portfolio
    res = (sb.table("tilt_portfolio_runs")
             .select("*")
             .eq("is_live", True)
             .eq("is_saved", True)
             .limit(1)
             .execute())
    if not res.data:
        return {"message": "No live portfolio set — skipping", "updated": False}

    live_run = res.data[0]

    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")

    def live_since_et(run: dict) -> str | None:
        """ET date a portfolio was designated live (tracking starts the session after)."""
        live_since = run.get("live_since")
        if not live_since:
            return None
        try:
            dt = datetime.fromisoformat(live_since)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(ET).strftime("%Y-%m-%d")
        except Exception:
            return None

    if trade_date:
        from services.performance import portfolio_id_for_date
        dates = [trade_date]

        # Backfilling inside the recorded history: use the portfolio live that day.
        cols = "date, live_portfolio_id"
        prv = sb.table("portfolio_performance").select(cols).lt("date", trade_date).order("date", desc=True).limit(1).execute()
        nxt = sb.table("portfolio_performance").select(cols).gt("date", trade_date).order("date").limit(1).execute()
        prev_row = prv.data[0] if prv.data else None
        next_row = nxt.data[0] if nxt.data else None

        def run_by_id(run_id) -> dict:
            if run_id == live_run.get("id"):
                return live_run
            r = sb.table("tilt_portfolio_runs").select("*").eq("id", run_id).limit(1).execute()
            if r.data:
                return r.data[0]
            # The run was deleted. If it is the portfolio on the row just before
            # trade_date, that row's end-of-day weights are its holdings going in.
            if prev_row and prev_row["live_portfolio_id"] == run_id:
                p = (sb.table("portfolio_performance")
                       .select("live_portfolio_name, foundational_ticker, drifted_weights")
                       .eq("date", prev_row["date"]).limit(1).execute()).data[0]
                if p.get("drifted_weights"):
                    from services.performance import fetch_profiles
                    profiles = fetch_profiles([w["ticker"] for w in p["drifted_weights"]])
                    return {
                        "id":                  run_id,
                        "name":                p["live_portfolio_name"],
                        "foundational_ticker": p["foundational_ticker"],
                        "portfolio":           [
                            {"ticker": w["ticker"], "weight": w["weight"], **profiles.get(w["ticker"], {})}
                            for w in p["drifted_weights"]
                        ],
                    }
            raise HTTPException(status_code=404, detail=f"Portfolio {run_id} live around {trade_date} no longer exists")

        if next_row:
            next_run = run_by_id(next_row["live_portfolio_id"])
            run_id   = portfolio_id_for_date(trade_date, prev_row, next_row, live_since_et(next_run))
            live_run = next_run if run_id == next_run.get("id") else run_by_id(run_id)
    else:
        from services.performance import fetch_trading_dates, resolve_trade_dates, session_cutoff_date

        sessions = fetch_trading_dates(session_cutoff_date(datetime.now(ET)))
        if not sessions:
            raise HTTPException(status_code=502, detail="Could not load trading sessions from FMP")

        live_since_date = live_since_et(live_run)

        last = (sb.table("portfolio_performance")
                  .select("date, live_portfolio_id")
                  .order("date", desc=True)
                  .limit(1)
                  .execute())
        last_row      = last.data[0] if last.data else {}
        last_recorded = last_row.get("date") if last_row.get("live_portfolio_id") == live_run.get("id") else None

        dates = resolve_trade_dates(sessions, last_recorded, live_since_date)
        if not dates:
            return {"message": "No new trading session to record", "updated": False}

    # Sequential: each date chains off the row upserted before it.
    for d in dates:
        payload = compute_daily_performance(live_run, trade_date=d)
        sb.table("portfolio_performance").upsert(payload, on_conflict="date").execute()

    # The cumulative index is the running product of every recorded daily
    # return since inception. Re-derive it over the whole history so a backfill
    # or re-run can never leave it out of step with the returns.
    from services.performance import rechain_cumulative
    history = (sb.table("portfolio_performance")
                 .select("date, portfolio_return, cumulative_return")
                 .order("date")
                 .limit(5000)
                 .execute())
    rechained = rechain_cumulative(history.data or [])
    for d, cum in rechained:
        sb.table("portfolio_performance").update({"cumulative_return": cum}).eq("date", d).execute()

    return {
        "message":          f"Performance recorded for {', '.join(dates)}",
        "portfolio":        payload["live_portfolio_name"],
        "portfolio_return": payload["portfolio_return"],
        "cumulative":       dict(rechained).get(payload["date"], payload["cumulative_return"]),
        "rechained":        len(rechained),
        "updated":          True,
    }


@router.delete("/performance/{date}")
async def delete_performance(date: str, authorization: str = Header(None)):
    """Delete a portfolio_performance row by date (YYYY-MM-DD). Use to remove holiday/erroneous entries."""
    secret = os.getenv("CRON_SECRET", "")
    if authorization != f"Bearer {secret}":
        raise HTTPException(status_code=401, detail="Unauthorized")

    from db.supabase import get_client
    sb = get_client()
    sb.table("portfolio_performance").delete().eq("date", date).execute()
    return {"deleted": date}


@router.post("/refresh-factors")
async def refresh_factors(authorization: str = Header(None)):
    """
    Daily cron — checks whether Ken French has published new factor data
    since the last cached date and upserts any new months found.
    """
    secret = os.getenv("CRON_SECRET", "")
    if authorization != f"Bearer {secret}":
        raise HTTPException(status_code=401, detail="Unauthorized")

    from db.supabase import get_client
    from services.factors import fetch_factors, factors_to_rows

    sb = get_client()

    # Latest date already cached
    cached = sb.table("ff_factors").select("date").order("date", desc=True).limit(1).execute()
    latest_cached = cached.data[0]["date"] if cached.data else None

    # Fetch from Ken French
    try:
        factor_df   = fetch_factors()
        factor_rows = factors_to_rows(factor_df)
    except Exception as exc:
        return {"message": f"Ken French fetch failed: {exc}", "updated": False}

    if not factor_rows:
        return {"message": "No factor data returned", "updated": False}

    latest_available = factor_rows[-1]["date"]

    if latest_cached and latest_available <= latest_cached:
        return {
            "message": f"Already up to date — latest: {latest_cached}",
            "updated": False,
        }

    # New months available — upsert
    for i in range(0, len(factor_rows), 500):
        sb.table("ff_factors").upsert(factor_rows[i : i + 500], on_conflict="date").execute()

    return {
        "message":       f"Factor data updated through {latest_available}",
        "updated":       True,
        "previous":      latest_cached,
        "new_latest":    latest_available,
        "months_added":  len([r for r in factor_rows if not latest_cached or r["date"] > latest_cached]),
    }
