from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional, Tuple

from services.mandy.insights import _annualized_return, analyze_provider_history

_JPM_RE = re.compile(r"\bj\.?\s*p\.?\s*morgan\b|\bjpmorgan\b", re.IGNORECASE)

AUM_TIER_ORDER = ("lt_250m", "250_500", "500_1000", "1000_2500", "2500_5000", "gt_5b")


def is_jpmorgan(name: str) -> bool:
    """Return True when a firm name refers to J.P. Morgan / JPMorgan."""
    return bool(name and _JPM_RE.search(name))


def _aum_tier(aum_usd: Optional[float]) -> str:
    v = float(aum_usd or 0.0)
    if v <= 0:
        return "unknown"
    if v < 250_000_000:
        return "lt_250m"
    if v < 500_000_000:
        return "250_500"
    if v < 1_000_000_000:
        return "500_1000"
    if v < 2_500_000_000:
        return "1000_2500"
    if v < 5_000_000_000:
        return "2500_5000"
    return "gt_5b"


def _mean(vals: List[float], digits: int = 2) -> Optional[float]:
    clean = [float(v) for v in vals if v is not None and not math.isnan(float(v))]
    if not clean:
        return None
    return round(sum(clean) / len(clean), digits)


def _compute_aum_growth(hist: List[Dict[str, Any]]) -> Tuple[Optional[float], Optional[float]]:
    """Return (1Y YoY AUM growth %, multi-year AUM CAGR %) from sorted historical filings."""
    pts = [
        (int(h["year"]), float(h["aum_usd"]))
        for h in hist
        if h.get("year") and h.get("aum_usd") and float(h["aum_usd"]) > 0
    ]
    if len(pts) < 2:
        return None, None
    pts.sort(key=lambda x: x[0])
    y_prev, a_prev = pts[-2]
    y_last, a_last = pts[-1]
    growth_1yr: Optional[float] = None
    if y_last > y_prev and a_prev > 0:
        g = ((a_last - a_prev) / a_prev) * 100.0
        if -90.0 <= g <= 300.0:
            growth_1yr = round(g, 2)

    y_first, a_first = pts[0]
    span = y_last - y_first
    cagr: Optional[float] = None
    if span >= 1 and a_first > 0 and a_last > 0:
        c = ((a_last / a_first) ** (1.0 / span) - 1.0) * 100.0
        if -75.0 <= c <= 150.0:
            cagr = round(c, 2)
    return growth_1yr, cagr


def _extract_client_metrics(inst: Dict[str, Any], prof: Dict[str, Any]) -> Dict[str, Any]:
    """Compute per-institution AUM growth, investment returns, and fee bps once."""
    hist = sorted(
        [h for h in (prof.get("historical_filings") or []) if h.get("year")],
        key=lambda x: int(x["year"]),
    )
    aum_1y, aum_cagr = _compute_aum_growth(hist)

    ret_1y = prof.get("return_1yr_pct")
    if ret_1y is None:
        hist_1y = [h["return_pct"] for h in hist if h.get("return_pct") is not None]
        if hist_1y:
            ret_1y = hist_1y[-1]
    if ret_1y is not None and not (-50.0 < float(ret_1y) < 80.0):
        ret_1y = None

    ret_5y = prof.get("return_5yr_pct")
    if ret_5y is None and len(hist) >= 2:
        hist_rets = [h["return_pct"] for h in hist[-5:] if h.get("return_pct") is not None]
        if len(hist_rets) >= 2:
            ret_5y = _annualized_return(hist_rets)
    if ret_5y is not None and not (-40.0 < float(ret_5y) < 60.0):
        ret_5y = None

    net_yield = prof.get("net_inv_yield_pct")
    if net_yield is not None and not (-10.0 < float(net_yield) < 30.0):
        net_yield = None

    est_bps = prof.get("estimated_fee_bps")
    if est_bps is not None:
        est_bps = float(est_bps)
        if not (0.0 < est_bps <= 500.0):
            est_bps = None

    return {
        "aum_growth_1yr_pct": round(float(aum_1y), 2) if aum_1y is not None else None,
        "aum_cagr_pct": round(float(aum_cagr), 2) if aum_cagr is not None else None,
        "return_1yr_pct": round(float(ret_1y), 2) if ret_1y is not None else None,
        "return_5yr_pct": round(float(ret_5y), 2) if ret_5y is not None else None,
        "net_inv_yield_pct": round(float(net_yield), 2) if net_yield is not None else None,
        "client_fee_bps": round(est_bps, 2) if est_bps is not None else None,
        "hist": hist,
    }


def _aggregate_fee_buckets(
    samples: List[Tuple[str, Optional[float], Optional[float]]],
) -> Dict[str, Dict[str, Any]]:
    """Group (bucket_key, fee_bps, fee_usd) into average fee bps and fee totals."""
    buckets: Dict[str, Dict[str, Any]] = {}
    for key, bps, fee_usd in samples:
        if not key or key == "unknown":
            continue
        b = buckets.setdefault(key, {"bps_vals": [], "total_fees_usd": 0.0, "mandate_count": 0})
        b["mandate_count"] += 1
        if bps is not None:
            b["bps_vals"].append(float(bps))
        if fee_usd and fee_usd > 0:
            b["total_fees_usd"] += float(fee_usd)
    out: Dict[str, Dict[str, Any]] = {}
    for key, b in buckets.items():
        out[key] = {
            "avg_fee_bps": _mean(b["bps_vals"], digits=1),
            "fee_sample_n": len(b["bps_vals"]),
            "mandate_count": b["mandate_count"],
            "total_fees_usd": round(b["total_fees_usd"], 2),
        }
    return out


def aggregate_summary_from_rows(
    insts: List[Dict[str, Any]],
    profs: List[Dict[str, Any]],
    events_count: int,
    contacts_count: int,
    backend: str,
) -> Dict[str, Any]:
    by_seg: Dict[str, Dict[str, Any]] = {}
    for r in insts:
        s = r["segment"]
        b = by_seg.setdefault(s, {"count": 0, "total_aum_usd": 0.0, "enriched": 0})
        b["count"] += 1
        b["total_aum_usd"] += float(r.get("aum_usd") or 0)
        if r.get("enrichment_status") == "enriched":
            b["enriched"] += 1

    ocio_counts: Dict[str, int] = {}
    cons_counts: Dict[str, int] = {}
    rfp_count = 0
    for p in profs:
        if p.get("current_ocio"):
            ocio_counts[p["current_ocio"]] = ocio_counts.get(p["current_ocio"], 0) + 1
        if p.get("investment_consultant"):
            cons_counts[p["investment_consultant"]] = cons_counts.get(p["investment_consultant"], 0) + 1
        if p.get("active_rfp"):
            rfp_count += 1

    return {
        "backend": backend,
        "total_institutions": len(insts),
        "total_aum_usd": round(sum(float(r.get("aum_usd") or 0) for r in insts), 2),
        "enriched_count": sum(1 for r in insts if r.get("enrichment_status") == "enriched"),
        "active_rfp_count": rfp_count,
        "total_events": events_count,
        "total_contacts": contacts_count,
        "by_segment": by_seg,
        "top_ocios": [[k, v] for k, v in sorted(ocio_counts.items(), key=lambda x: -x[1])[:15]],
        "top_consultants": [[k, v] for k, v in sorted(cons_counts.items(), key=lambda x: -x[1])[:15]],
    }


_EVENT_ROLE_MAP = {
    "ocio_hire": ("win", "ocio"),
    "consultant_hire": ("win", "consultant"),
    "manager_hire": ("win", "manager"),
    "termination": ("loss", "manager"),
}


def _new_competitor_entry(firm: str) -> Dict[str, Any]:
    return {
        "name": firm,
        "roles": set(),
        "mandate_ids": set(),
        "total_aum_usd": 0.0,
        "total_fees_usd": 0.0,
        "segments": {},
        "clients": [],
        "wins_by_role": {"ocio": 0, "consultant": 0, "manager": 0},
        "losses_by_role": {"ocio": 0, "consultant": 0, "manager": 0},
        "win_loss_events": [],
        "_wl_keys": set(),
    }


def _infer_termination_role(headline: str) -> str:
    low = (headline or "").lower()
    if "ocio" in low or "outsourced cio" in low:
        return "ocio"
    if "consultant" in low:
        return "consultant"
    return "manager"


def aggregate_competitors(
    rows: List[Tuple[Dict[str, Any], Dict[str, Any]]],
    events: Optional[List[Dict[str, Any]]] = None,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    agg: Dict[str, Dict[str, Any]] = {}
    canonical_lookup: Dict[str, str] = {}

    def _resolve_firm(firm: str) -> str:
        clean = (firm or "").strip()
        if not clean:
            return ""
        low = clean.lower()
        return canonical_lookup.setdefault(low, clean)

    def _get_entry(firm: str) -> Optional[Dict[str, Any]]:
        resolved = _resolve_firm(firm)
        if not resolved:
            return None
        return agg.setdefault(resolved, _new_competitor_entry(resolved))

    def _record_wl(
        firm: str,
        outcome: str,
        service_type: str,
        year_or_date: str,
        inst_id: Optional[str],
        inst_name: Optional[str],
        source: str,
        counterparty: Optional[str] = None,
        headline: Optional[str] = None,
    ) -> None:
        entry = _get_entry(firm)
        if not entry:
            return
        dedupe_key = (outcome, service_type, str(year_or_date), str(inst_id or inst_name or ""), source)
        if dedupe_key in entry["_wl_keys"]:
            return
        entry["_wl_keys"].add(dedupe_key)
        bucket = "wins_by_role" if outcome == "win" else "losses_by_role"
        if service_type in entry[bucket]:
            entry[bucket][service_type] += 1
        entry["win_loss_events"].append(
            {
                "outcome": outcome,
                "service_type": service_type,
                "date": str(year_or_date),
                "institution_id": inst_id,
                "institution_name": inst_name,
                "counterparty": counterparty,
                "source": source,
                "headline": headline,
            }
        )

    def _record(
        firm: str,
        role: str,
        inst: Dict[str, Any],
        metrics: Dict[str, Any],
        fee_usd: Optional[float] = None,
        codes: Optional[List[str]] = None,
    ) -> None:
        entry = _get_entry(firm)
        if not entry:
            return
        entry["roles"].add(role)
        iid = inst["id"]
        aum = float(inst.get("aum_usd") or 0.0)
        provider_fee_bps: Optional[float] = None
        if fee_usd and fee_usd > 0 and aum > 0:
            bps = (float(fee_usd) / aum) * 10000.0
            if 0.0 < bps <= 500.0:
                provider_fee_bps = round(bps, 1)
        effective_fee_bps = provider_fee_bps
        if effective_fee_bps is None and role in ("ocio", "consultant"):
            effective_fee_bps = metrics.get("client_fee_bps")

        if iid not in entry["mandate_ids"]:
            entry["mandate_ids"].add(iid)
            entry["total_aum_usd"] += aum
            seg = inst.get("segment") or "unknown"
            entry["segments"][seg] = entry["segments"].get(seg, 0) + 1
            entry["clients"].append(
                {
                    "id": iid,
                    "name": inst["name"],
                    "segment": seg,
                    "sub_segment": inst.get("sub_segment"),
                    "state": inst.get("state"),
                    "aum_usd": aum,
                    "aum_tier": _aum_tier(aum),
                    "role": role,
                    "fee_usd": fee_usd,
                    "provider_fee_bps": provider_fee_bps,
                    "client_fee_bps": metrics.get("client_fee_bps"),
                    "effective_fee_bps": effective_fee_bps,
                    "aum_growth_1yr_pct": metrics.get("aum_growth_1yr_pct"),
                    "aum_cagr_pct": metrics.get("aum_cagr_pct"),
                    "return_1yr_pct": metrics.get("return_1yr_pct"),
                    "return_5yr_pct": metrics.get("return_5yr_pct"),
                    "net_inv_yield_pct": metrics.get("net_inv_yield_pct"),
                    "service_codes": codes or [],
                    "opportunity_score": inst.get("opportunity_score") or 0,
                }
            )
        elif fee_usd:
            for c in entry["clients"]:
                if c["id"] == iid and not c.get("fee_usd"):
                    c["fee_usd"] = fee_usd
                    if provider_fee_bps is not None:
                        c["provider_fee_bps"] = provider_fee_bps
                        c["effective_fee_bps"] = provider_fee_bps
        if fee_usd and fee_usd > 0:
            entry["total_fees_usd"] += float(fee_usd)

    for inst, prof in rows:
        metrics = _extract_client_metrics(inst, prof)
        if prof.get("current_ocio"):
            _record(prof["current_ocio"], "ocio", inst, metrics)
        if prof.get("investment_consultant"):
            _record(prof["investment_consultant"], "consultant", inst, metrics)
        if prof.get("custodian"):
            _record(prof["custodian"], "custodian", inst, metrics)
        for m in prof.get("incumbent_managers") or []:
            _record(
                m.get("name") or m.get("raw_name") or "",
                m.get("role") or "manager",
                inst,
                metrics,
                fee_usd=m.get("fee_usd"),
                codes=m.get("service_codes"),
            )

        # Filing-derived wins & losses across service types
        prov_hist = analyze_provider_history(metrics["hist"])
        for sw in prov_hist.get("ocio_switches") or []:
            _record_wl(sw["to"], "win", "ocio", str(sw["year"]), inst["id"], inst["name"], "filing", counterparty=sw["from"])
            _record_wl(sw["from"], "loss", "ocio", str(sw["year"]), inst["id"], inst["name"], "filing", counterparty=sw["to"])
        for sw in prov_hist.get("consultant_switches") or []:
            _record_wl(sw["to"], "win", "consultant", str(sw["year"]), inst["id"], inst["name"], "filing", counterparty=sw["from"])
            _record_wl(sw["from"], "loss", "consultant", str(sw["year"]), inst["id"], inst["name"], "filing", counterparty=sw["to"])
        for add in prov_hist.get("manager_additions") or []:
            _record_wl(add["firm"], "win", "manager", str(add["year"]), inst["id"], inst["name"], "filing")
        for rem in prov_hist.get("manager_removals") or []:
            _record_wl(rem["firm"], "loss", "manager", str(rem["year"]), inst["id"], inst["name"], "filing")

    # Trade-press mandate events (hires & terminations)
    for ev in events or []:
        ev_type = ev.get("event_type") or ""
        if ev_type not in _EVENT_ROLE_MAP:
            continue
        outcome, svc_role = _EVENT_ROLE_MAP[ev_type]
        if ev_type == "termination":
            svc_role = _infer_termination_role(ev.get("headline") or "")
        for firm in ev.get("entities_mentioned") or []:
            if not isinstance(firm, str) or not firm.strip():
                continue
            _record_wl(
                firm,
                outcome,
                svc_role,
                ev.get("published_date") or "recent",
                ev.get("institution_id"),
                ev.get("institution_name"),
                "press",
                headline=ev.get("headline"),
            )

    out = []
    for entry in agg.values():
        clients = sorted(entry["clients"], key=lambda x: -(x.get("aum_usd") or 0.0))
        aum_1y_vals = [c["aum_growth_1yr_pct"] for c in clients if c.get("aum_growth_1yr_pct") is not None]
        aum_cagr_vals = [c["aum_cagr_pct"] for c in clients if c.get("aum_cagr_pct") is not None]
        ret_1y_vals = [c["return_1yr_pct"] for c in clients if c.get("return_1yr_pct") is not None]
        ret_5y_vals = [c["return_5yr_pct"] for c in clients if c.get("return_5yr_pct") is not None]
        yield_vals = [c["net_inv_yield_pct"] for c in clients if c.get("net_inv_yield_pct") is not None]
        fee_bps_vals = [c["effective_fee_bps"] for c in clients if c.get("effective_fee_bps") is not None]

        fees_by_segment = _aggregate_fee_buckets(
            [(c.get("segment") or "unknown", c.get("effective_fee_bps"), c.get("fee_usd")) for c in clients]
        )
        fees_by_aum_tier = _aggregate_fee_buckets(
            [(c.get("aum_tier") or "unknown", c.get("effective_fee_bps"), c.get("fee_usd")) for c in clients]
        )

        total_wins = sum(entry["wins_by_role"].values())
        total_losses = sum(entry["losses_by_role"].values())
        wl_events = sorted(entry["win_loss_events"], key=lambda x: str(x.get("date") or ""), reverse=True)[:25]

        out.append(
            {
                "name": entry["name"],
                "is_jpmorgan": is_jpmorgan(entry["name"]),
                "roles": sorted(entry["roles"]),
                "mandate_count": len(entry["mandate_ids"]),
                "total_aum_usd": round(entry["total_aum_usd"], 2),
                "total_fees_usd": round(entry["total_fees_usd"], 2),
                "segments": entry["segments"],
                "wins_by_role": entry["wins_by_role"],
                "losses_by_role": entry["losses_by_role"],
                "total_wins": total_wins,
                "total_losses": total_losses,
                "net_wins": total_wins - total_losses,
                "win_loss_events": wl_events,
                "avg_aum_growth_1yr_pct": _mean(aum_1y_vals),
                "avg_aum_cagr_pct": _mean(aum_cagr_vals),
                "aum_growth_sample_n": len(aum_cagr_vals) or len(aum_1y_vals),
                "avg_return_1yr_pct": _mean(ret_1y_vals),
                "avg_return_5yr_pct": _mean(ret_5y_vals),
                "avg_net_inv_yield_pct": _mean(yield_vals),
                "performance_sample_n": max(len(ret_1y_vals), len(ret_5y_vals), len(yield_vals)),
                "avg_fee_bps": _mean(fee_bps_vals, digits=1),
                "fee_sample_n": len(fee_bps_vals),
                "fees_by_segment": fees_by_segment,
                "fees_by_aum_tier": fees_by_aum_tier,
                "clients": clients,
            }
        )

    out.sort(key=lambda x: (-x["mandate_count"], -x["total_wins"], -x["total_aum_usd"]))
    top = out[:limit]
    top_names = {c["name"] for c in top}
    # Always include J.P. Morgan entries so the spotlight firm is never truncated by limit.
    jpm_extras = [c for c in out[limit:] if c["is_jpmorgan"] and c["name"] not in top_names]
    return top + jpm_extras


def aggregate_insights(
    pairs: List[Tuple[Dict[str, Any], Dict[str, Any]]],
    category: Optional[str] = None,
    severity: Optional[str] = None,
    segment: Optional[str] = None,
    limit: int = 120,
) -> Dict[str, Any]:
    sev_rank = {"high": 0, "medium": 1, "info": 2}
    items: List[Dict[str, Any]] = []
    benchmarks_by_seg: Dict[str, Dict[str, Any]] = {}
    counts_by_cat: Dict[str, int] = {}

    for inst, prof in pairs:
        seg = inst.get("segment") or "unknown"
        pb = prof.get("peer_benchmarks") or {}
        if pb and seg not in benchmarks_by_seg:
            benchmarks_by_seg[seg] = pb
        if segment and seg != segment:
            continue
        for ins in prof.get("insights") or []:
            cat = ins.get("category") or "general"
            counts_by_cat[cat] = counts_by_cat.get(cat, 0) + 1
            if category and cat != category:
                continue
            if severity and ins.get("severity") != severity:
                continue
            items.append(
                {
                    **ins,
                    "institution_id": inst["id"],
                    "institution_name": inst["name"],
                    "segment": seg,
                    "sub_segment": inst.get("sub_segment"),
                    "state": inst.get("state"),
                    "aum_usd": inst.get("aum_usd"),
                    "opportunity_score": inst.get("opportunity_score") or 0,
                    "current_ocio": prof.get("current_ocio"),
                    "investment_consultant": prof.get("investment_consultant"),
                    "years_of_history": len(prof.get("historical_filings") or []),
                }
            )

    items.sort(key=lambda x: (sev_rank.get(x.get("severity") or "info", 2), -(x.get("aum_usd") or 0)))
    return {
        "total_insights": len(items),
        "counts_by_category": counts_by_cat,
        "peer_benchmarks": benchmarks_by_seg,
        "items": items[:limit],
    }


_YM_PATH_RE = re.compile(r"/(20[0-2]\d)[/-](0[1-9]|1[0-2])(?:/|$|\b)")
_YEAR_RE = re.compile(r"\b(20[0-2]\d)\b")


def _extract_report_recency(as_of: Optional[str], title: str, url: str) -> Tuple[Optional[int], Optional[str], str]:
    """Extract (report_year, report_date_label, sort_key) from citation metadata, title, and URL."""
    for text in (as_of or "", url, title):
        m_ym = _YM_PATH_RE.search(text)
        if m_ym:
            yr, mo = int(m_ym.group(1)), m_ym.group(2)
            label = f"{yr}-{mo}"
            return yr, label, f"{yr}-{mo}-00"
    years: List[int] = []
    for text in (as_of or "", title, url):
        for m in _YEAR_RE.finditer(text):
            years.append(int(m.group(1)))
    if years:
        # Prefer the most recent plausible report year (capped at 2029)
        yr = max(years)
        return yr, str(yr), f"{yr}-00-00"
    return None, None, ""


_PORTFOLIO_EXCLUDE_KW = (
    "proxy statement",
    "schedule 14a",
    "information statement",
    "earnings review",
    "business update",
    "ferc ",
    "ferc_",
    "pcaobus",
    "uscourts",
    "case 0:",
    "notary",
    "summary plan description",
    "_spd",
    "spd.pdf",
    "401k",
    "401(k)",
    "savings plan",
    "savings investment plan",
    "return of organization exempt",
    "990_pdf_archive",
    "lordabbett",
    "actionsxchangerepository",
    "state of pensions",
    "equable",
    "nrc.gov",
    "10-k",
    "10-q",
    "form 8-k",
    "quarterly report",
    "obligated group",
)

_PORTFOLIO_INCLUDE_RE = re.compile(
    r"(?<![a-z])("
    r"investment[\s_-]+(policy|report|portfolio|performance|review|committee|board|summary|strategy|update|program|annual)"
    r"|asset[\s_-]+allocation"
    r"|ips(?![a-z])"
    r"|portfolio[\s_-]+(report|review|performance|summary|update)"
    r"|endowment[\s_-]+(report|investment|performance|review|update)"
    r"|foundation[\s_-]+(performance|investment|endowment)"
    r"|quarterly[\s_-]+investment"
    r"|annual[\s_-]+investment"
    r"|outsourced[\s_-]+cio"
    r"|ocio(?![a-z])"
    r")(?![a-z])",
    re.IGNORECASE,
)


def _is_investment_portfolio_pdf(title: str, url: str, parsed_intel: bool) -> bool:
    """Keep only PDFs explicitly about an institution's investment portfolio."""
    blob = f"{title} {url}".lower()
    if any(k in blob for k in _PORTFOLIO_EXCLUDE_KW):
        return False
    if _PORTFOLIO_INCLUDE_RE.search(blob):
        return True
    if parsed_intel:
        return True
    return False


def _is_pdf_citation(cit: Dict[str, Any]) -> bool:
    url = (cit.get("url") or "").strip().lower()
    if not url.startswith("http"):
        return False
    field = (cit.get("field") or "").lower()
    source = (cit.get("source") or "").lower()
    if field == "asset_allocation_pdf":
        return True
    if ".pdf" in url or "application/pdf" in url or "documentpdf" in url or "archive.aspx" in url:
        return True
    if "institutional pdf" in source or "website pdf" in source:
        return True
    return False


def aggregate_report_pdfs(
    rows: List[Tuple[Dict[str, Any], Dict[str, Any]]],
    segment: Optional[str] = None,
    q: Optional[str] = None,
    parsed_only: bool = False,
    limit: int = 200,
) -> Dict[str, Any]:
    """Aggregate investment report PDFs discovered during enrichment, sorted by recency."""
    merged: Dict[Tuple[str, str], Dict[str, Any]] = {}
    ql = (q or "").strip().lower()

    for inst, prof in rows:
        seg = inst.get("segment") or "unknown"
        if segment and seg != segment:
            continue
        iid = inst["id"]
        discovered_at = inst.get("last_enriched_at") or prof.get("updated_at") or ""

        for cit in prof.get("citations") or []:
            if not isinstance(cit, dict) or not _is_pdf_citation(cit):
                continue
            url = (cit.get("url") or "").strip()
            field = cit.get("field") or ""
            source = cit.get("source") or ""
            val = (cit.get("value") or "").strip()
            is_parsed = field == "asset_allocation_pdf" or "pdf pp." in source.lower()

            key = (iid, url)
            existing = merged.get(key)
            if existing:
                if is_parsed:
                    existing["parsed_intel"] = True
                    existing["source"] = source or existing["source"]
                if val and field == "discovered_pdf":
                    existing["title"] = val
                continue

            title = val if field != "asset_allocation_pdf" and val else (url.rsplit("/", 1)[-1] or "Investment Report PDF")
            rep_yr, rep_label, sort_key = _extract_report_recency(cit.get("as_of"), title, url)
            merged[key] = {
                "institution_id": iid,
                "institution_name": inst.get("name") or iid,
                "segment": seg,
                "sub_segment": inst.get("sub_segment"),
                "state": inst.get("state"),
                "aum_usd": inst.get("aum_usd"),
                "current_ocio": prof.get("current_ocio"),
                "investment_consultant": prof.get("investment_consultant"),
                "title": title,
                "url": url,
                "source": source or "PDF Discovery",
                "parsed_intel": is_parsed,
                "report_year": rep_yr,
                "report_date": rep_label,
                "discovered_at": discovered_at,
                "_sort_key": sort_key,
            }

    items = [
        x
        for x in merged.values()
        if _is_investment_portfolio_pdf(x["title"], x["url"], x["parsed_intel"])
    ]
    if parsed_only:
        items = [x for x in items if x["parsed_intel"]]
    if ql:
        items = [
            x
            for x in items
            if ql in (x["institution_name"] or "").lower()
            or ql in (x["title"] or "").lower()
            or ql in (x["url"] or "").lower()
            or ql in (x.get("current_ocio") or "").lower()
            or ql in (x.get("investment_consultant") or "").lower()
        ]

    items.sort(
        key=lambda x: (x["_sort_key"], str(x.get("discovered_at") or ""), float(x.get("aum_usd") or 0.0)),
        reverse=True,
    )
    for x in items:
        x.pop("_sort_key", None)

    parsed_count = sum(1 for x in items if x["parsed_intel"])
    inst_count = len({x["institution_id"] for x in items})
    return {
        "total": len(items),
        "parsed_count": parsed_count,
        "institution_count": inst_count,
        "items": items[:limit],
    }
