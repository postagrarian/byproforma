from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

_AUTHORITATIVE_SOURCE_MARKERS = (
    "irs form 990",
    "form 990",
    "dol form 5500",
    "dol efast2",
    "sec 10-k",
    "sec edgar",
    "public plans data",
    "propublica",
)


def _parse_iso_days_old(iso_ts: Optional[str], now: datetime) -> Optional[int]:
    if not iso_ts:
        return None
    try:
        cleaned = str(iso_ts).replace("Z", "+00:00")
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0, (now - dt).days)
    except Exception:
        return None


def compute_fidelity_score(
    inst: Dict[str, Any],
    profile: Optional[Dict[str, Any]] = None,
    contacts: Optional[List[Dict[str, Any]]] = None,
    events: Optional[List[Dict[str, Any]]] = None,
    *,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """
    Compute an explainable Data Fidelity Score (0-100) reflecting timeliness,
    primary-source authority/corroboration, profile completeness, and multi-year depth.
    """
    cur_dt = now or datetime.now(timezone.utc)
    cur_yr = cur_dt.year
    prof = profile or {}
    citations = prof.get("citations") or []
    hist = prof.get("historical_filings") or []
    ct_list = contacts or []
    ev_list = events or []

    factors: List[Dict[str, Any]] = []

    # 1. Timeliness & Recency (0-30 pts)
    aum_yr = inst.get("aum_as_of_year")
    if aum_yr:
        age = max(0, cur_yr - int(aum_yr))
        if age <= 1:
            yr_pts = 20.0
        elif age == 2:
            yr_pts = 15.0
        elif age == 3:
            yr_pts = 10.0
        elif age == 4:
            yr_pts = 6.0
        else:
            yr_pts = 2.0
    else:
        yr_pts = 2.0

    days_since_enrich = _parse_iso_days_old(inst.get("last_enriched_at"), cur_dt)
    if days_since_enrich is not None:
        if days_since_enrich <= 30:
            enrich_pts = 10.0
        elif days_since_enrich <= 90:
            enrich_pts = 7.0
        elif days_since_enrich <= 180:
            enrich_pts = 4.0
        else:
            enrich_pts = 2.0
    elif inst.get("enrichment_status") == "enriched":
        enrich_pts = 6.0
    elif inst.get("enrichment_status") == "filing_extracted":
        enrich_pts = 4.0
    else:
        enrich_pts = 0.0

    timeliness_pts = min(30.0, yr_pts + enrich_pts)
    factors.append(
        {
            "factor": "Timeliness & Recency",
            "points": round(timeliness_pts, 1),
            "max_points": 30.0,
            "detail": (
                f"Latest AUM filing FY{aum_yr}" if aum_yr else "No filing year recorded"
            )
            + (
                f"; enriched {days_since_enrich}d ago"
                if days_since_enrich is not None
                else "; not yet deep-enriched"
            ),
        }
    )

    # 2. Primary Source Authority & Corroboration (0-35 pts)
    inst_src = (inst.get("source_name") or "").lower()
    has_primary_registry = any(m in inst_src for m in _AUTHORITATIVE_SOURCE_MARKERS)
    primary_cits = 0
    web_cits = 0
    confs: List[float] = []
    for c in citations:
        csrc = (c.get("source") or "").lower()
        if any(m in csrc for m in _AUTHORITATIVE_SOURCE_MARKERS):
            primary_cits += 1
        elif csrc:
            web_cits += 1
        if c.get("confidence") is not None:
            try:
                confs.append(float(c["confidence"]))
            except Exception:
                pass

    auth_pts = 8.0 if has_primary_registry else 2.0
    if primary_cits >= 3:
        auth_pts += 17.0
    elif primary_cits >= 1:
        auth_pts += 12.0
    elif prof and inst.get("enrichment_status") in ("filing_extracted", "enriched"):
        auth_pts += 6.0

    corroboration_pts = 0.0
    if primary_cits >= 1 and (web_cits >= 1 or len(ev_list) >= 1):
        corroboration_pts = 10.0
    elif web_cits >= 2 or len(ev_list) >= 2:
        corroboration_pts = 6.0
    elif confs and (sum(confs) / len(confs)) >= 0.9:
        corroboration_pts = 5.0

    authority_pts = min(35.0, auth_pts + corroboration_pts)
    factors.append(
        {
            "factor": "Source Authority & Corroboration",
            "points": round(authority_pts, 1),
            "max_points": 35.0,
            "detail": f"{primary_cits} primary filing citation(s), {web_cits} web/PDF citation(s), {len(ev_list)} signal(s)",
        }
    )

    # 3. Profile Completeness (0-25 pts)
    comp_pts = 0.0
    populated_fields: List[str] = []
    if prof.get("current_ocio") or prof.get("investment_consultant"):
        comp_pts += 7.0
        populated_fields.append("OCIO/Consultant")
    if prof.get("asset_allocation"):
        comp_pts += 6.0
        populated_fields.append("Allocation")
    if prof.get("total_fees_usd") or prof.get("estimated_fee_bps") is not None:
        comp_pts += 4.0
        populated_fields.append("Fees")
    if any(
        prof.get(k) is not None
        for k in ("funded_ratio_pct", "spending_rate_pct", "net_inv_yield_pct", "return_1yr_pct")
    ):
        comp_pts += 4.0
        populated_fields.append("Performance/Funding")
    if ct_list or "Key Contacts:" in (prof.get("dossier_summary") or ""):
        comp_pts += 4.0
        populated_fields.append("Contacts")

    comp_pts = min(25.0, comp_pts)
    factors.append(
        {
            "factor": "Profile Completeness",
            "points": round(comp_pts, 1),
            "max_points": 25.0,
            "detail": (
                f"Populated: {', '.join(populated_fields)}"
                if populated_fields
                else "Discovery metadata only — run Deep Dive to extract profile fields"
            ),
        }
    )

    # 4. Multi-Year Historical Depth (0-10 pts)
    yrs_cnt = len({h.get("year") for h in hist if h.get("year")})
    if yrs_cnt >= 5:
        hist_pts = 10.0
    elif yrs_cnt >= 3:
        hist_pts = 7.0
    elif yrs_cnt >= 1:
        hist_pts = 4.0
    else:
        hist_pts = 0.0

    factors.append(
        {
            "factor": "Multi-Year Depth",
            "points": round(hist_pts, 1),
            "max_points": 10.0,
            "detail": f"{yrs_cnt} historical filing year(s) tracked" if yrs_cnt else "Single-period snapshot only",
        }
    )

    total = round(min(100.0, timeliness_pts + authority_pts + comp_pts + hist_pts), 1)
    if total >= 75.0:
        grade = "High"
    elif total >= 45.0:
        grade = "Moderate"
    else:
        grade = "Low"

    if inst.get("enrichment_status") == "discovered" and not citations:
        summary = f"Baseline discovery record (FY{aum_yr or 'N/A'}) — run Deep Dive for verified filings & web intel."
    else:
        summary = f"{grade} fidelity ({total:.0f}/100): {yrs_cnt}yr history, {primary_cits} filing citations, {len(populated_fields)}/5 profile pillars."

    return {
        "score": total,
        "grade": grade,
        "summary": summary,
        "factors": factors,
    }
