from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from services.mandy.base import BaseAgent
from services.mandy.insights import compute_peer_benchmarks, generate_institution_insights
from services.mandy.models import PRIMARY_CONSULTANTS


def _fmt_usd(val: Optional[float]) -> str:
    if not val:
        return "N/A"
    if val >= 1e9:
        return f"${val / 1e9:.2f}B"
    if val >= 1e6:
        return f"${val / 1e6:.0f}M"
    return f"${val:,.0f}"


def _event_year(ev: Dict[str, Any]) -> int:
    pd = ev.get("published_date") or ""
    return int(pd[:4]) if len(pd) >= 4 and pd[:4].isdigit() else 0


class SynthesisScoringAgent(BaseAgent):
    """
    Stage 2 Agent #7 — Entity Reconciliation, Opportunity Scoring & Dossier Synthesis.

    Reconciles filing-derived profiles against newer web/trade-press mandate events,
    computes an explainable OCIO Opportunity Score (0-100), and builds a crisp
    institutional competitive dossier per prospect.
    """

    agent_name = "SynthesisScoringAgent"
    stage = "synthesis"

    def _reconcile_events_into_profile(
        self,
        inst: Dict[str, Any],
        profile: Dict[str, Any],
        events: List[Dict[str, Any]],
    ) -> Tuple[Dict[str, Any], bool]:
        now_yr = datetime.now(timezone.utc).year
        filing_yr = inst.get("aum_as_of_year") or 0
        citations = list(profile.get("citations") or [])
        managers = list(profile.get("incumbent_managers") or [])

        active_rfp = False
        has_recent_cio_change = False
        terminated_firms = set()
        hired_ocio_yr = 0
        hired_cons_yr = 0

        for ev in events:
            et = ev.get("event_type")
            eyr = _event_year(ev)
            ents = ev.get("entities_mentioned") or []
            pub = ev.get("source_publication") or "Trade Press"
            url = ev.get("source_url")

            if et in ("rfp", "mandate_review") and (eyr == 0 or now_yr - eyr <= 1):
                active_rfp = True
            if et == "cio_change" and (eyr == 0 or now_yr - eyr <= 2):
                has_recent_cio_change = True
            if et == "termination":
                if eyr == 0 or now_yr - eyr <= 1:
                    active_rfp = True
                for firm in ents:
                    terminated_firms.add((firm, eyr))

            if et == "ocio_hire" and ents:
                if not profile.get("current_ocio") or eyr >= max(filing_yr, hired_ocio_yr):
                    hired_ocio_yr = max(hired_ocio_yr, eyr)
                    profile["current_ocio"] = ents[0]
                    profile["ocio_source"] = f"{pub} ({ev.get('published_date') or 'recent'})"
                    if eyr:
                        profile["ocio_tenure_years"] = max(0.0, float(now_yr - eyr))
                    citations.append(
                        {
                            "field": "current_ocio",
                            "value": ents[0],
                            "source": pub,
                            "url": url,
                            "as_of": ev.get("published_date"),
                            "confidence": ev.get("confidence", 0.85),
                        }
                    )
            elif et == "consultant_hire" and ents:
                if not profile.get("investment_consultant") or eyr >= max(filing_yr, hired_cons_yr):
                    hired_cons_yr = max(hired_cons_yr, eyr)
                    profile["investment_consultant"] = ents[0]
                    profile["consultant_source"] = f"{pub} ({ev.get('published_date') or 'recent'})"
                    if eyr:
                        profile["consultant_tenure_years"] = max(0.0, float(now_yr - eyr))
                    citations.append(
                        {
                            "field": "investment_consultant",
                            "value": ents[0],
                            "source": pub,
                            "url": url,
                            "as_of": ev.get("published_date"),
                            "confidence": ev.get("confidence", 0.82),
                        }
                    )
            elif et == "manager_hire" and ents:
                for firm in ents:
                    if not any(m.get("name") == firm for m in managers):
                        managers.append(
                            {
                                "name": firm,
                                "role": "manager",
                                "service_desc": ev.get("headline", "")[:120],
                                "fee_usd": None,
                                "source": f"{pub} ({ev.get('published_date') or ''})",
                            }
                        )

        # If an incumbent OCIO/consultant was explicitly terminated after the last filing and no replacement is recorded yet
        for firm, tyr in terminated_firms:
            if profile.get("current_ocio") == firm and tyr >= max(filing_yr, hired_ocio_yr):
                profile["ocio_source"] = f"{profile.get('ocio_source') or 'Filing'} (termination reported {tyr or 'recently'})"
            if profile.get("investment_consultant") == firm and tyr >= max(filing_yr, hired_cons_yr):
                profile["consultant_source"] = f"{profile.get('consultant_source') or 'Filing'} (termination reported {tyr or 'recently'})"

        profile["active_rfp"] = active_rfp
        profile["incumbent_managers"] = managers
        profile["citations"] = citations
        return profile, has_recent_cio_change

    def _compute_opportunity_score(
        self,
        inst: Dict[str, Any],
        profile: Dict[str, Any],
        contacts: List[Dict[str, Any]],
        events: List[Dict[str, Any]],
        *,
        has_recent_cio_change: bool = False,
    ) -> Tuple[float, List[Dict[str, Any]]]:
        score = 0.0
        breakdown: List[Dict[str, Any]] = []

        def add(pts: float, factor: str, detail: str) -> None:
            nonlocal score
            score += pts
            breakdown.append({"points": pts, "factor": factor, "detail": detail})

        if profile.get("active_rfp"):
            add(25.0, "Active RFP / Mandate Review", "Recent RFP, termination, or mandate review detected in public/trade-press feeds")

        if has_recent_cio_change:
            add(20.0, "CIO / Leadership Transition", "Recent CIO or investment leadership change (high mandate re-evaluation window)")

        aum = float(inst.get("aum_usd") or 0.0)
        if 500_000_000 <= aum <= 2_500_000_000:
            add(15.0, "Core OCIO AUM Sweet Spot", f"{_fmt_usd(aum)} sits squarely in the $500M–$2.5B OCIO core band")
        elif 250_000_000 <= aum <= 5_000_000_000:
            add(10.0, "Target AUM Range", f"{_fmt_usd(aum)} within the $250M–$5B target band")

        ocio = profile.get("current_ocio")
        cons = profile.get("investment_consultant")
        ocio_tenure = profile.get("ocio_tenure_years")
        if not ocio and cons:
            add(15.0, "Non-Discretionary Consultant Only", f"Uses {cons} (non-discretionary) with no OCIO identified — strong conversion candidate")
        elif not ocio and not cons:
            add(12.0, "No OCIO Identified", "No incumbent OCIO found in public filings or trade press")
        elif ocio and ocio_tenure is not None and ocio_tenure >= 5.0:
            add(12.0, "Mature OCIO Tenure", f"Incumbent OCIO ({ocio}) tenure ≥ {ocio_tenure:.0f} yrs — prime review cycle")
        elif ocio and ocio in PRIMARY_CONSULTANTS:
            add(8.0, "Consultant-Led OCIO", f"Incumbent ({ocio}) is a consultant-model OCIO — competitive displacement opportunity")

        seg = inst.get("segment")
        funded = profile.get("funded_ratio_pct")
        if seg in ("private_db", "public_db") and funded is not None:
            if 85.0 <= funded <= 108.0:
                add(10.0, "DB LDI / Hibernation Inflection", f"Funded ratio {funded:.1f}% sits in the 85–108% de-risking/OCIO inflection zone")
            elif funded < 75.0:
                add(8.0, "DB Return-Gap Pressure", f"Funded ratio {funded:.1f}% (<75%) increases demand for multi-asset alpha/OCIO")
        elif seg == "endowment_foundation" and inst.get("sub_segment") == "hospital_health_system":
            add(8.0, "Hospital Operating/Liquidity Complexity", "Health systems increasingly outsource long-term pools to OCIOs")
        elif seg == "insurance" and inst.get("sub_segment") in ("mutual_insurer", "health_plan_insurer", "pc_insurer"):
            add(8.0, "Insurance General Account Outsourcing", f"{inst.get('sub_segment')} segment has high external multi-asset/fixed-income OCIO adoption")

        alloc = profile.get("asset_allocation") or {}
        alts_pct = sum(
            float(alloc.get(k) or 0.0)
            for k in ("private_equity", "real_assets", "hedge_funds", "private_credit", "private_equity_alts", "other_alternatives_990")
        )
        mgr_cnt = len(profile.get("incumbent_managers") or [])
        if alts_pct >= 20.0 or mgr_cnt >= 4:
            add(8.0, "Multi-Manager / Alts Complexity", f"{mgr_cnt} disclosed providers / {alts_pct:.0f}% alternatives exposure")

        fee_bps = profile.get("estimated_fee_bps")
        if fee_bps is not None and fee_bps >= 40.0:
            add(5.0, "Fee Compression Angle", f"Disclosed investment fee load ~{fee_bps:.1f} bps")

        if contacts:
            cio_ct = [c for c in contacts if c.get("role_category") == "cio"]
            add(5.0 if cio_ct else 3.0, "Decision-Maker Contacts Mapped", f"{len(contacts)} officer/investment contacts identified from filings")

        if any(e.get("event_type") == "termination" for e in events):
            add(8.0, "Recent Mandate Turnover", "Recent manager/consultant termination reported")

        ins_list = profile.get("insights") or []
        ins_cats = {i.get("category") for i in ins_list if i.get("severity") in ("high", "medium")}
        if "performance" in ins_cats:
            add(10.0, "Performance Lag vs Peers / Hurdle", "Multi-year filings show trailing returns or yield vs peer group")
        if "fees" in ins_cats:
            add(8.0, "Above-Peer / Rising Fee Load", "Disclosed fees sit meaningfully above segment peer median")
        if "provider_churn" in ins_cats:
            add(10.0, "Active Provider Switching", "Multi-year filings show recurring advisor/manager changes")

        return round(min(100.0, score), 1), breakdown

    def _build_dossier(
        self,
        inst: Dict[str, Any],
        profile: Dict[str, Any],
        contacts: List[Dict[str, Any]],
        events: List[Dict[str, Any]],
        score: float,
    ) -> str:
        parts: List[str] = []
        seg_label = (inst.get("sub_segment") or inst.get("segment") or "").replace("_", " ").title()
        loc = ", ".join(x for x in (inst.get("city"), inst.get("state")) if x)
        fy = f" (FY{inst['aum_as_of_year']})" if inst.get("aum_as_of_year") else ""
        parts.append(
            f"{inst['name']} is a US {seg_label} ({loc or 'US'}) with {_fmt_usd(inst.get('aum_usd'))} in assets{fy}. Opportunity Score: {score:.0f}/100."
        )

        incumbents: List[str] = []
        if profile.get("current_ocio"):
            incumbents.append(f"OCIO: {profile['current_ocio']} ({profile.get('ocio_source') or 'public source'})")
        if profile.get("investment_consultant"):
            incumbents.append(f"Consultant: {profile['investment_consultant']} ({profile.get('consultant_source') or 'public source'})")
        if profile.get("custodian"):
            incumbents.append(f"Custodian: {profile['custodian']}")
        if incumbents:
            parts.append("Incumbent Setup: " + "; ".join(incumbents) + ".")
        else:
            parts.append("Incumbent Setup: No OCIO or investment consultant disclosed in parsed filings/headlines yet.")

        mgrs = profile.get("incumbent_managers") or []
        if mgrs:
            top_m = []
            for m in mgrs[:5]:
                fee_s = f" (${m['fee_usd']:,.0f})" if m.get("fee_usd") else ""
                top_m.append(f"{m['name']}{fee_s}")
            parts.append("Disclosed Providers/Managers: " + ", ".join(top_m) + (f" (+{len(mgrs) - 5} more)." if len(mgrs) > 5 else "."))

        metrics: List[str] = []
        if profile.get("funded_ratio_pct") is not None:
            metrics.append(f"Funded Ratio: {profile['funded_ratio_pct']:.1f}%")
        if profile.get("discount_rate_pct") is not None:
            metrics.append(f"Discount/Assumed Rate: {profile['discount_rate_pct']:.2f}%")
        if profile.get("spending_rate_pct") is not None:
            metrics.append(f"Spending Rate: {profile['spending_rate_pct']:.2f}%")
        if profile.get("net_inv_yield_pct") is not None:
            metrics.append(f"Net Inv Yield: {profile['net_inv_yield_pct']:.2f}%")
        if profile.get("total_fees_usd"):
            bps_s = f" (~{profile['estimated_fee_bps']:.1f} bps)" if profile.get("estimated_fee_bps") else ""
            metrics.append(f"Reported Inv Fees: ${profile['total_fees_usd']:,.0f}{bps_s}")
        if metrics:
            parts.append("Key Metrics: " + " | ".join(metrics) + ".")

        alloc = profile.get("asset_allocation") or {}
        if alloc:
            a_str = ", ".join(
                f"{k.replace('_', ' ').title()}: {v:.1f}%"
                for k, v in sorted(alloc.items(), key=lambda x: -float(x[1]))
            )
            parts.append(f"Asset Allocation ({profile.get('allocation_as_of') or 'latest'}): {a_str}.")

        if contacts:
            c_str = "; ".join(f"{c['full_name']} ({c['title']})" for c in contacts[:4])
            parts.append(f"Key Contacts: {c_str}.")

        if events:
            top_ev = events[0]
            parts.append(
                f"Latest Signal ({top_ev.get('published_date') or 'recent'}, {top_ev.get('source_publication')}): [{top_ev['event_type'].upper()}] {top_ev['headline']}"
            )

        return " ".join(parts)

    def run(
        self,
        institution_ids: Optional[List[str]] = None,
        segment: Optional[str] = None,
        limit: int = 50,
    ) -> Dict[str, Any]:
        if institution_ids:
            insts = self.store.get_institutions_by_ids(institution_ids)
        else:
            insts, _ = self.store.list_institutions(segment=segment, sort_by="aum_desc", limit=limit)

        if not insts:
            return {"processed": 0, "upserted": 0, "insights_generated": 0}

        all_pairs = self.store.get_all_enriched_pairs()
        peer_benchmarks = compute_peer_benchmarks(all_pairs)
        profiles_map = self.store.get_profiles_map([i["id"] for i in insts])

        now_iso = datetime.now(timezone.utc).isoformat()
        processed = 0
        insights_total = 0
        updated_insts: List[Dict[str, Any]] = []
        updated_profiles: List[Dict[str, Any]] = []

        for inst in insts:
            processed += 1
            profile = dict(profiles_map.get(inst["id"]) or {"institution_id": inst["id"]})
            events = self.store.get_events(institution_id=inst["id"], limit=20)
            contacts = self.store.get_contacts(inst["id"])

            profile, has_recent_cio_change = self._reconcile_events_into_profile(inst, profile, events)

            seg_bench = peer_benchmarks.get(inst.get("segment") or "unknown", {})
            insights_list, hist_metrics = generate_institution_insights(inst, profile, seg_bench, events)
            profile["insights"] = insights_list
            profile["peer_benchmarks"] = seg_bench
            if hist_metrics.get("ocio_tenure_years") and not profile.get("ocio_tenure_years"):
                profile["ocio_tenure_years"] = float(hist_metrics["ocio_tenure_years"])
            if hist_metrics.get("consultant_tenure_years") and not profile.get("consultant_tenure_years"):
                profile["consultant_tenure_years"] = float(hist_metrics["consultant_tenure_years"])
            if hist_metrics.get("return_5yr_ann_pct") is not None and profile.get("return_5yr_pct") is None:
                profile["return_5yr_pct"] = hist_metrics["return_5yr_ann_pct"]
            insights_total += len(insights_list)

            score, breakdown = self._compute_opportunity_score(
                inst, profile, contacts, events, has_recent_cio_change=has_recent_cio_change
            )
            profile["dossier_summary"] = self._build_dossier(inst, profile, contacts, events, score)
            updated_profiles.append(profile)

            inst["opportunity_score"] = score
            inst["score_breakdown"] = breakdown
            inst["enrichment_status"] = "enriched"
            inst["last_enriched_at"] = now_iso
            updated_insts.append(inst)

        self.store.upsert_profiles(updated_profiles)
        upserted = self.store.upsert_institutions(updated_insts)
        return {
            "processed": processed,
            "upserted": upserted,
            "insights_generated": insights_total,
        }
