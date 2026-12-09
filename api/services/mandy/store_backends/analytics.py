from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple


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


def aggregate_competitors(
    rows: List[Tuple[Dict[str, Any], Dict[str, Any]]],
    limit: int = 50,
) -> List[Dict[str, Any]]:
    agg: Dict[str, Dict[str, Any]] = {}

    def _record(
        firm: str,
        role: str,
        inst: Dict[str, Any],
        fee_usd: Optional[float] = None,
        codes: Optional[List[str]] = None,
    ) -> None:
        firm = (firm or "").strip()
        if not firm:
            return
        entry = agg.setdefault(
            firm,
            {
                "name": firm,
                "roles": set(),
                "mandate_ids": set(),
                "total_aum_usd": 0.0,
                "total_fees_usd": 0.0,
                "segments": {},
                "clients": [],
            },
        )
        entry["roles"].add(role)
        iid = inst["id"]
        if iid not in entry["mandate_ids"]:
            entry["mandate_ids"].add(iid)
            aum = float(inst.get("aum_usd") or 0.0)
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
                    "role": role,
                    "fee_usd": fee_usd,
                    "service_codes": codes or [],
                    "opportunity_score": inst.get("opportunity_score") or 0,
                }
            )
        elif fee_usd:
            for c in entry["clients"]:
                if c["id"] == iid and not c.get("fee_usd"):
                    c["fee_usd"] = fee_usd
        if fee_usd and fee_usd > 0:
            entry["total_fees_usd"] += float(fee_usd)

    for inst, prof in rows:
        if prof.get("current_ocio"):
            _record(prof["current_ocio"], "ocio", inst)
        if prof.get("investment_consultant"):
            _record(prof["investment_consultant"], "consultant", inst)
        if prof.get("custodian"):
            _record(prof["custodian"], "custodian", inst)
        for m in prof.get("incumbent_managers") or []:
            _record(
                m.get("name") or m.get("raw_name") or "",
                m.get("role") or "manager",
                inst,
                fee_usd=m.get("fee_usd"),
                codes=m.get("service_codes"),
            )

    out = []
    for entry in agg.values():
        clients = sorted(entry["clients"], key=lambda x: -(x.get("aum_usd") or 0.0))
        out.append(
            {
                "name": entry["name"],
                "roles": sorted(entry["roles"]),
                "mandate_count": len(entry["mandate_ids"]),
                "total_aum_usd": round(entry["total_aum_usd"], 2),
                "total_fees_usd": round(entry["total_fees_usd"], 2),
                "segments": entry["segments"],
                "clients": clients,
            }
        )

    out.sort(key=lambda x: (-x["mandate_count"], -x["total_aum_usd"]))
    return out[:limit]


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
