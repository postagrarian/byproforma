from __future__ import annotations

import asyncio
from typing import List, Optional
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from services.mandy.models import MAX_AUM_USD, MIN_AUM_USD
from services.mandy.orchestrator import MandyOrchestrator
from services.mandy.store import MandyStore

router = APIRouter()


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


def _store() -> MandyStore:
    return MandyStore()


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
    sort_by: str = Query("aum_desc", pattern="^(aum_desc|aum_asc|score_desc|name_asc)$"),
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
    )
    return {"total": total, "limit": limit, "offset": offset, "items": items}


@router.get("/institutions/{institution_id:path}")
def get_mandy_institution(institution_id: str):
    """Full competitive dossier: institution + intel profile + contacts + mandate events."""
    store = _store()
    inst = store.get_institution(institution_id)
    if not inst:
        raise HTTPException(status_code=404, detail=f"Institution not found: {institution_id}")
    return {
        "institution": inst,
        "profile": store.get_profile(institution_id),
        "contacts": store.get_contacts(institution_id),
        "events": store.get_events(institution_id=institution_id, limit=30),
    }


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


@router.get("/insights")
def list_mandy_insights(
    category: Optional[str] = None,
    severity: Optional[str] = None,
    segment: Optional[str] = None,
    limit: int = Query(120, ge=1, le=300),
):
    """Cross-sectional peer benchmarks and actionable multi-year insights (performance, fees, churn, tenure, funding)."""
    return _store().get_insights(category=category, severity=severity, segment=segment, limit=limit)


@router.get("/runs")
def list_mandy_runs(limit: int = Query(30, ge=1, le=100)):
    """Multi-agent execution log."""
    return _store().list_runs(limit=limit)


@router.post("/run/scouts")
async def trigger_scouts(body: ScoutRunRequest):
    """Kick off Stage 1 Universe Scouts in the background."""
    orch = MandyOrchestrator()
    asyncio.get_event_loop().run_in_executor(
        None,
        lambda: orch.run_scouts(
            segments=body.segments,
            min_aum=body.min_aum,
            max_aum=body.max_aum,
            include_dol_bulk=body.include_dol_bulk,
            force_refresh=body.force_refresh,
        ),
    )
    return {"status": "started", "stage": "scouts", "segments": body.segments or "all"}


@router.post("/run/enrich")
async def trigger_enrich(body: EnrichRunRequest):
    """Kick off Stage 2 Deep Intelligence (Filing -> WebIntel -> Synthesis) in the background."""
    orch = MandyOrchestrator()
    asyncio.get_event_loop().run_in_executor(
        None,
        lambda: orch.run_enrichment(
            institution_ids=body.institution_ids,
            segments=body.segments,
            per_segment_limit=body.per_segment_limit,
            download_990_xml=body.download_990_xml,
            load_dol_sch_c=body.load_dol_sch_c,
            run_web_intel=body.run_web_intel,
            scrape_websites=body.scrape_websites,
        ),
    )
    return {"status": "started", "stage": "enrich", "per_segment_limit": body.per_segment_limit}


@router.post("/run/market-sweep")
async def trigger_market_sweep():
    """Kick off global trade-press headline sweep (P&I, ai-cio, FIN News, II, FundFire)."""
    orch = MandyOrchestrator()
    asyncio.get_event_loop().run_in_executor(None, orch.run_market_sweep)
    return {"status": "started", "stage": "market_sweep"}
