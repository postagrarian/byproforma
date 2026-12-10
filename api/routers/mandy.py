from __future__ import annotations

import csv
import io
import threading
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from typing import Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from services.mandy.models import MAX_AUM_USD, MIN_AUM_USD
from services.mandy.orchestrator import MandyOrchestrator
from services.mandy.store import MandyStore

router = APIRouter()

_EXECUTOR = ThreadPoolExecutor(max_workers=3, thread_name_prefix="mandy-bg")
_JOB_LOCK = threading.Lock()
_ACTIVE_JOBS: Dict[str, bool] = {}


class ScoutRunRequest(BaseModel):
    segments: Optional[List[str]] = None
    min_aum: float = MIN_AUM_USD
    max_aum: float = MAX_AUM_USD
    include_dol_bulk: bool = True
    force_refresh: bool = False


class EnrichRunRequest(BaseModel):
    institution_ids: Optional[List[str]] = None
    segments: Optional[List[str]] = None
    per_segment_limit: int = 15
    download_990_xml: bool = True
    load_dol_sch_c: bool = True
    run_web_intel: bool = True
    scrape_websites: bool = True
    parse_10k_footnotes: bool = True
    deep_history: bool = True


class DeepDiveRequest(BaseModel):
    website_url: Optional[str] = None
    custom_query: Optional[str] = None
    include_related: bool = True
    download_990_xml: bool = True
    load_dol_sch_c: bool = True
    run_web_intel: bool = True
    scrape_websites: bool = True
    parse_10k_footnotes: bool = True


@lru_cache(maxsize=1)
def _store() -> MandyStore:
    return MandyStore()


def _dispatch_job(job_key: str, fn) -> bool:
    """Schedule a background pipeline job unless an identical stage job is already active."""
    with _JOB_LOCK:
        if _ACTIVE_JOBS.get(job_key):
            return False
        _ACTIVE_JOBS[job_key] = True

    def _runner() -> None:
        try:
            fn()
        finally:
            with _JOB_LOCK:
                _ACTIVE_JOBS.pop(job_key, None)

    _EXECUTOR.submit(_runner)
    return True


@router.get("/summary")
def mandy_summary():
    """Aggregate universe counts, AUM, enrichment progress, top OCIOs/consultants, and RFP count."""
    return _store().get_summary()


@router.get("/institutions")
def list_mandy_institutions(
    segment: Optional[str] = None,
    sub_segment: Optional[str] = None,
    state: Optional[str] = None,
    min_aum: Optional[float] = None,
    max_aum: Optional[float] = None,
    enrichment_status: Optional[str] = None,
    ocio: Optional[str] = None,
    consultant: Optional[str] = None,
    has_rfp: Optional[bool] = None,
    q: Optional[str] = None,
    bundle_related: bool = False,
    sort_by: str = Query("aum_desc", pattern="^(aum_desc|aum_asc|score_desc|fidelity_desc|name_asc)$"),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    items, total = _store().list_institutions(
        segment=segment,
        sub_segment=sub_segment,
        state=state,
        min_aum=min_aum,
        max_aum=max_aum,
        enrichment_status=enrichment_status,
        ocio=ocio,
        consultant=consultant,
        has_rfp=has_rfp,
        q=q,
        sort_by=sort_by,
        limit=limit,
        offset=offset,
        bundle_related=bundle_related,
    )
    return {"total": total, "limit": limit, "offset": offset, "items": items}


@router.get("/export")
def export_mandy_institutions_csv(
    segment: Optional[str] = None,
    sub_segment: Optional[str] = None,
    state: Optional[str] = None,
    min_aum: Optional[float] = None,
    max_aum: Optional[float] = None,
    enrichment_status: Optional[str] = None,
    ocio: Optional[str] = None,
    consultant: Optional[str] = None,
    has_rfp: Optional[bool] = None,
    q: Optional[str] = None,
    bundle_related: bool = False,
    sort_by: str = Query("score_desc", pattern="^(aum_desc|aum_asc|score_desc|fidelity_desc|name_asc)$"),
    limit: int = Query(1000, ge=1, le=5000),
):
    """Export filtered prospects as a clean institutional CSV."""
    items, _ = _store().list_institutions(
        segment=segment,
        sub_segment=sub_segment,
        state=state,
        min_aum=min_aum,
        max_aum=max_aum,
        enrichment_status=enrichment_status,
        ocio=ocio,
        consultant=consultant,
        has_rfp=has_rfp,
        q=q,
        sort_by=sort_by,
        limit=limit,
        offset=0,
        bundle_related=bundle_related,
    )
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "id", "name", "segment", "sub_segment", "city", "state",
        "aum_usd", "aum_as_of_year", "opportunity_score",
        "fidelity_score", "fidelity_grade",
        "bundle_count", "bundle_aum_usd",
        "enrichment_status",
        "current_ocio", "investment_consultant", "custodian",
        "funded_ratio_pct", "estimated_fee_bps", "total_fees_usd", "active_rfp",
        "website", "ein", "cik", "dol_plan_num",
    ])
    for inst in items:
        p = inst.get("profile") or {}
        fid = inst.get("fidelity") or {}
        bnd = inst.get("bundle") or {}
        writer.writerow([
            inst.get("id", ""),
            inst.get("name", ""),
            inst.get("segment", ""),
            inst.get("sub_segment", ""),
            inst.get("city", ""),
            inst.get("state", ""),
            inst.get("aum_usd", ""),
            inst.get("aum_as_of_year", ""),
            inst.get("opportunity_score", ""),
            fid.get("score", ""),
            fid.get("grade", ""),
            bnd.get("bundle_count", 1),
            bnd.get("bundle_aum_usd", inst.get("aum_usd", "")),
            inst.get("enrichment_status", ""),
            p.get("current_ocio", ""),
            p.get("investment_consultant", ""),
            p.get("custodian", ""),
            p.get("funded_ratio_pct", ""),
            p.get("estimated_fee_bps", ""),
            p.get("total_fees_usd", ""),
            bool(p.get("active_rfp")),
            inst.get("website", ""),
            inst.get("ein", ""),
            inst.get("cik", ""),
            inst.get("dol_plan_num", ""),
        ])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="mandy_prospects.csv"'},
    )


@router.post("/institutions/{institution_id:path}/deep-dive")
async def trigger_deep_dive(institution_id: str, body: DeepDiveRequest):
    """Run a targeted Deep Dive (site crawl, filings, Serper/PDF, sibling bundle) on one institution."""
    store = _store()
    inst = store.get_institution(institution_id)
    if not inst:
        raise HTTPException(status_code=404, detail=f"Institution not found: {institution_id}")

    orch = MandyOrchestrator(store=store)
    job_key = f"deep_dive:{institution_id}"
    started = _dispatch_job(
        job_key,
        lambda: orch.run_deep_dive(
            institution_id,
            website_url=body.website_url,
            custom_query=body.custom_query,
            include_related=body.include_related,
            download_990_xml=body.download_990_xml,
            load_dol_sch_c=body.load_dol_sch_c,
            run_web_intel=body.run_web_intel,
            scrape_websites=body.scrape_websites,
            parse_10k_footnotes=body.parse_10k_footnotes,
        ),
    )
    return {
        "status": "started" if started else "already_running",
        "stage": "deep_dive",
        "institution_id": institution_id,
        "include_related": body.include_related,
    }


@router.get("/institutions/{institution_id:path}")
def get_mandy_institution(institution_id: str):
    """Full competitive dossier: institution + intel profile + contacts + mandate events + fidelity + related bundle."""
    dossier = _store().get_dossier(institution_id)
    if not dossier:
        raise HTTPException(status_code=404, detail=f"Institution not found: {institution_id}")
    return dossier


@router.get("/events")
def list_mandy_events(
    institution_id: Optional[str] = None,
    event_type: Optional[str] = None,
    limit: int = Query(50, ge=1, le=200),
):
    """Recent RFP, OCIO/consultant/manager hire, termination, and CIO change headlines."""
    return _store().get_events(institution_id=institution_id, event_type=event_type, limit=limit)


@router.get("/competitors")
def list_mandy_competitors(limit: int = Query(60, ge=1, le=200)):
    """Reverse-indexed service provider & competitor landscape (OCIOs, consultants, managers, custodians)."""
    return _store().get_competitors(limit=limit)


@router.get("/reports")
def list_mandy_report_pdfs(
    segment: Optional[str] = None,
    q: Optional[str] = None,
    parsed_only: bool = False,
    limit: int = Query(200, ge=1, le=500),
):
    """Investment report PDFs discovered during enrichment, sorted by recency."""
    return _store().get_report_pdfs(
        segment=segment,
        q=q,
        parsed_only=parsed_only,
        limit=limit,
    )


@router.get("/insights")
def list_mandy_insights(
    category: Optional[str] = None,
    severity: Optional[str] = None,
    segment: Optional[str] = None,
    limit: int = Query(120, ge=1, le=300),
):
    """Cross-sectional peer benchmarks and actionable multi-year insights."""
    return _store().get_insights(category=category, severity=severity, segment=segment, limit=limit)


@router.get("/runs")
def list_mandy_runs(limit: int = Query(30, ge=1, le=100)):
    """Multi-agent execution log."""
    return _store().list_runs(limit=limit)


@router.get("/jobs")
def list_active_jobs():
    """Currently executing in-process background pipeline keys."""
    with _JOB_LOCK:
        return {"active_jobs": sorted(_ACTIVE_JOBS.keys())}


@router.post("/run/scouts")
async def trigger_scouts(body: ScoutRunRequest):
    """Kick off Stage 1 Universe Scouts in the background (deduplicated)."""
    orch = MandyOrchestrator(store=_store())
    started = _dispatch_job(
        "scouts",
        lambda: orch.run_scouts(
            segments=body.segments,
            min_aum=body.min_aum,
            max_aum=body.max_aum,
            include_dol_bulk=body.include_dol_bulk,
            force_refresh=body.force_refresh,
        ),
    )
    return {
        "status": "started" if started else "already_running",
        "stage": "scouts",
        "segments": body.segments or "all",
    }


@router.post("/run/enrich")
async def trigger_enrich(body: EnrichRunRequest):
    """Kick off Stage 2 Deep Intelligence (Filing -> WebIntel -> Synthesis) in the background."""
    orch = MandyOrchestrator(store=_store())
    job_key = (
        f"enrich:{','.join(sorted(body.institution_ids))}"
        if body.institution_ids
        else "enrich:batch"
    )
    started = _dispatch_job(
        job_key,
        lambda: orch.run_enrichment(
            institution_ids=body.institution_ids,
            segments=body.segments,
            per_segment_limit=body.per_segment_limit,
            download_990_xml=body.download_990_xml,
            load_dol_sch_c=body.load_dol_sch_c,
            run_web_intel=body.run_web_intel,
            scrape_websites=body.scrape_websites,
            parse_10k_footnotes=body.parse_10k_footnotes,
            deep_history=body.deep_history,
        ),
    )
    return {
        "status": "started" if started else "already_running",
        "stage": "enrich",
        "per_segment_limit": body.per_segment_limit,
    }


@router.post("/run/market-sweep")
async def trigger_market_sweep():
    """Kick off global trade-press headline sweep (P&I, ai-cio, FIN News, II, FundFire)."""
    orch = MandyOrchestrator(store=_store())
    started = _dispatch_job("market_sweep", orch.run_market_sweep)
    return {
        "status": "started" if started else "already_running",
        "stage": "market_sweep",
    }
