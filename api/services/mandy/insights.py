from __future__ import annotations

import math
import statistics
from typing import Any, Dict, List, Optional, Set, Tuple

from services.mandy.models import stable_id

# Institutional reference baselines used only when a segment has < 5 enriched peers
# in the database yet (labelled transparently as 'reference_baseline' vs 'peer_cohort').
_REFERENCE_BENCHMARKS: Dict[str, Dict[str, float]] = {
    "endowment_foundation": {
        "median_fee_bps": 28.0,
        "p75_fee_bps": 45.0,
        "median_return_pct": 7.5,
        "median_alts_pct": 25.0,
        "median_spending_pct": 4.8,
    },
    "public_db": {
        "median_fee_bps": 35.0,
        "p75_fee_bps": 52.0,
        "median_return_pct": 7.4,
        "median_funded_pct": 78.0,
        "median_alts_pct": 24.0,
    },
    "private_db": {
        "median_fee_bps": 22.0,
        "p75_fee_bps": 34.0,
        "median_return_pct": 6.2,
        "median_funded_pct": 94.0,
        "median_alts_pct": 12.0,
    },
    "insurance": {
        "median_fee_bps": 15.0,
        "p75_fee_bps": 24.0,
        "median_net_inv_yield_pct": 3.8,
        "median_alts_pct": 6.0,
    },
}


def _median(vals: List[float]) -> Optional[float]:
    clean = [float(v) for v in vals if v is not None and not math.isnan(float(v))]
    if not clean:
        return None
    return round(statistics.median(clean), 2)


def _percentile(vals: List[float], p: float) -> Optional[float]:
    clean = sorted(float(v) for v in vals if v is not None and not math.isnan(float(v)))
    if not clean:
        return None
    idx = min(len(clean) - 1, max(0, int(round((len(clean) - 1) * p))))
    return round(clean[idx], 2)


def _annualized_return(annual_pcts: List[float]) -> Optional[float]:
    """Geometric annualized return (%) from a sequence of annual % returns."""
    clean = [float(x) for x in annual_pcts if x is not None and -95.0 < float(x) < 200.0]
    if not clean:
        return None
    prod = 1.0
    for r in clean:
        prod *= (1.0 + r / 100.0)
    if prod <= 0:
        return None
    return round((prod ** (1.0 / len(clean)) - 1.0) * 100.0, 2)


def _alts_pct(alloc: Optional[Dict[str, float]]) -> Optional[float]:
    if not alloc:
        return None
    val = sum(
        float(alloc.get(k) or 0.0)
        for k in (
            "private_equity",
            "real_assets",
            "hedge_funds",
            "private_credit",
            "private_equity_alts",
            "other_alternatives_990",
        )
    )
    return round(val, 1)


def compute_peer_benchmarks(
    pairs: List[Tuple[Dict[str, Any], Dict[str, Any]]]
) -> Dict[str, Dict[str, Any]]:
    """Compute cross-sectional peer medians per segment from enriched database records."""
    by_seg: Dict[str, Dict[str, List[float]]] = {}
    counts: Dict[str, int] = {}

    for inst, prof in pairs:
        seg = inst.get("segment") or "unknown"
        counts[seg] = counts.get(seg, 0) + 1
        bucket = by_seg.setdefault(
            seg,
            {"fee_bps": [], "return_pct": [], "funded_pct": [], "yield_pct": [], "alts_pct": [], "spending_pct": []},
        )
        if prof.get("estimated_fee_bps") is not None and 0 < float(prof["estimated_fee_bps"]) < 300:
            bucket["fee_bps"].append(float(prof["estimated_fee_bps"]))

        # Prefer 5Y > 3Y derived > 1Y return for cross-sectional return peer median
        ret_val = prof.get("return_5yr_pct")
        if ret_val is None:
            hist = sorted(prof.get("historical_filings") or [], key=lambda x: x.get("year") or 0)
            hist_rets = [h["return_pct"] for h in hist[-5:] if h.get("return_pct") is not None]
            ret_val = _annualized_return(hist_rets) if hist_rets else prof.get("return_1yr_pct")
        if ret_val is not None and -40 < float(ret_val) < 60:
            bucket["return_pct"].append(float(ret_val))

        if prof.get("funded_ratio_pct") is not None and 10 < float(prof["funded_ratio_pct"]) < 250:
            bucket["funded_pct"].append(float(prof["funded_ratio_pct"]))
        if prof.get("net_inv_yield_pct") is not None and 0 < float(prof["net_inv_yield_pct"]) < 25:
            bucket["yield_pct"].append(float(prof["net_inv_yield_pct"]))
        if prof.get("spending_rate_pct") is not None and 0 < float(prof["spending_rate_pct"]) < 25:
            bucket["spending_pct"].append(float(prof["spending_rate_pct"]))
        ap = _alts_pct(prof.get("asset_allocation"))
        if ap is not None and ap > 0:
            bucket["alts_pct"].append(ap)

    out: Dict[str, Dict[str, Any]] = {}
    all_segs = set(by_seg.keys()) | set(_REFERENCE_BENCHMARKS.keys())
    for seg in all_segs:
        b = by_seg.get(seg, {})
        ref = _REFERENCE_BENCHMARKS.get(seg, {})
        n_peers = counts.get(seg, 0)

        def _pick(key: str, ref_key: str, min_n: int = 4) -> Tuple[Optional[float], str]:
            vals = b.get(key) or []
            if len(vals) >= min_n:
                return _median(vals), "peer_cohort"
            if ref_key in ref:
                return ref[ref_key], "reference_baseline"
            return _median(vals), "small_sample"

        med_fee, fee_src = _pick("fee_bps", "median_fee_bps")
        p75_fee = _percentile(b.get("fee_bps") or [], 0.75) if len(b.get("fee_bps") or []) >= 4 else ref.get("p75_fee_bps")
        med_ret, ret_src = _pick("return_pct", "median_return_pct")
        med_fnd, _ = _pick("funded_pct", "median_funded_pct")
        med_yld, _ = _pick("yield_pct", "median_net_inv_yield_pct")
        med_alts, _ = _pick("alts_pct", "median_alts_pct")
        med_spend, _ = _pick("spending_pct", "median_spending_pct")

        out[seg] = {
            "segment": seg,
            "peer_count": n_peers,
            "fee_sample_n": len(b.get("fee_bps") or []),
            "return_sample_n": len(b.get("return_pct") or []),
            "median_fee_bps": med_fee,
            "p75_fee_bps": p75_fee,
            "fee_benchmark_source": fee_src,
            "median_return_pct": med_ret,
            "return_benchmark_source": ret_src,
            "median_funded_pct": med_fnd,
            "median_net_inv_yield_pct": med_yld,
            "median_alts_pct": med_alts,
            "median_spending_pct": med_spend,
        }
    return out


def analyze_provider_history(
    historical_filings: List[Dict[str, Any]]
) -> Dict[str, Any]:
    """
    Analyze year-over-year filing history for provider switches, additions/terminations,
    and consecutive incumbent tenure.
    """
    hist = sorted(
        [h for h in (historical_filings or []) if h.get("year")],
        key=lambda x: int(x["year"]),
    )
    if not hist:
        return {
            "years_tracked": 0,
            "ocio_tenure_years": None,
            "consultant_tenure_years": None,
            "ocio_switches": [],
            "consultant_switches": [],
            "manager_additions": [],
            "manager_removals": [],
            "total_provider_changes": 0,
        }

    # Track OCIO and Consultant switches & consecutive recent tenure
    ocio_series = [(int(h["year"]), h.get("ocio")) for h in hist if h.get("ocio")]
    cons_series = [(int(h["year"]), h.get("consultant")) for h in hist if h.get("consultant")]

    def _tenure_and_switches(series: List[Tuple[int, str]]) -> Tuple[Optional[int], List[Dict[str, Any]]]:
        if not series:
            return None, []
        switches: List[Dict[str, Any]] = []
        for (y1, f1), (y2, f2) in zip(series, series[1:]):
            if f1.lower() != f2.lower():
                switches.append({"year": y2, "from": f1, "to": f2})
        latest_firm = series[-1][1]
        latest_yr = series[-1][0]
        earliest_consecutive_yr = latest_yr
        for yr, firm in reversed(series[:-1]):
            if firm.lower() == latest_firm.lower():
                earliest_consecutive_yr = yr
            else:
                break
        # Tenure is span across consecutive observed filing years (at least 1 year)
        tenure = max(1, (latest_yr - earliest_consecutive_yr) + 1)
        return tenure, switches

    ocio_tenure, ocio_switches = _tenure_and_switches(ocio_series)
    cons_tenure, cons_switches = _tenure_and_switches(cons_series)

    # Track year-over-year external manager roster churn (Form 5500 Sch C / Form 990 / 10-K)
    mgr_additions: List[Dict[str, Any]] = []
    mgr_removals: List[Dict[str, Any]] = []
    mgr_years = [(int(h["year"]), set(h.get("managers") or [])) for h in hist if h.get("managers")]
    for (y1, s1), (y2, s2) in zip(mgr_years, mgr_years[1:]):
        added = sorted(s2 - s1)
        dropped = sorted(s1 - s2)
        for f in added:
            mgr_additions.append({"year": y2, "firm": f})
        for f in dropped:
            mgr_removals.append({"year": y2, "firm": f})

    total_changes = len(ocio_switches) * 2 + len(cons_switches) * 2 + len(mgr_additions) + len(mgr_removals)
    return {
        "years_tracked": len(hist),
        "year_range": f"{hist[0]['year']}–{hist[-1]['year']}" if len(hist) > 1 else str(hist[0]["year"]),
        "ocio_tenure_years": ocio_tenure,
        "consultant_tenure_years": cons_tenure,
        "ocio_switches": ocio_switches,
        "consultant_switches": cons_switches,
        "manager_additions": mgr_additions,
        "manager_removals": mgr_removals,
        "total_provider_changes": total_changes,
    }


def generate_institution_insights(
    inst: Dict[str, Any],
    profile: Dict[str, Any],
    peer_bench: Dict[str, Any],
    events: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Generate quantified, cited competitive intelligence insights for a single institution
    using multi-year filing history + peer-group benchmarks.
    Returns (insights_list, history_metrics_summary).
    """
    insights: List[Dict[str, Any]] = []
    seg = inst.get("segment") or "unknown"
    hist = sorted(
        [h for h in (profile.get("historical_filings") or []) if h.get("year")],
        key=lambda x: int(x["year"]),
    )
    prov_stats = analyze_provider_history(hist)
    yrs_str = prov_stats.get("year_range") or str(inst.get("aum_as_of_year") or "latest")

    def add_insight(
        category: str,
        severity: str,
        headline: str,
        detail: str,
        metric_value: Optional[float] = None,
        peer_median: Optional[float] = None,
        delta: Optional[float] = None,
    ) -> None:
        insights.append({
            "id": stable_id(inst["id"], category, headline)[:16],
            "category": category,
            "severity": severity,
            "headline": headline,
            "detail": detail,
            "metric_value": metric_value,
            "peer_median": peer_median,
            "delta": delta,
            "years_analyzed": yrs_str,
        })

    # ── 1. INVESTMENT PERFORMANCE SUFFERING / HURDLE MISS ────────────────────
    hist_rets = [(int(h["year"]), float(h["return_pct"])) for h in hist if h.get("return_pct") is not None]
    ann_3yr = _annualized_return([r for _, r in hist_rets[-3:]]) if len(hist_rets) >= 2 else None
    ann_5yr = _annualized_return([r for _, r in hist_rets[-5:]]) if len(hist_rets) >= 4 else None
    if profile.get("return_5yr_pct") is not None:
        best_ret = float(profile["return_5yr_pct"])
        ret_window = "5Y ann."
    elif ann_5yr is not None:
        best_ret = ann_5yr
        ret_window = f"{min(5, len(hist_rets))}Y ann."
    elif ann_3yr is not None:
        best_ret = ann_3yr
        ret_window = f"{min(3, len(hist_rets))}Y ann."
    else:
        best_ret = profile.get("return_1yr_pct")
        ret_window = "1Y"

    peer_med_ret = peer_bench.get("median_return_pct")
    if best_ret is not None and peer_med_ret is not None:
        delta_pct = round(best_ret - peer_med_ret, 2)
        if delta_pct <= -1.0:
            sev = "high" if delta_pct <= -2.0 else "medium"
            src_note = "peer median" if peer_bench.get("return_benchmark_source") == "peer_cohort" else "segment benchmark"
            add_insight(
                "performance",
                sev,
                f"Performance lagging: {ret_window} return {best_ret:.1f}% ({delta_pct:+.1f}% vs {src_note})",
                f"Observed {ret_window} return of {best_ret:.2f}% trails the {seg.replace('_', ' ')} {src_note} ({peer_med_ret:.2f}%) by {abs(delta_pct)*100:.0f} bps/yr across {yrs_str}.",
                metric_value=best_ret,
                peer_median=peer_med_ret,
                delta=delta_pct,
            )

    # DB Pension actual return vs its own assumed return / EROA hurdle
    hurdle = profile.get("eroa_pct") or profile.get("discount_rate_pct")
    if seg in ("public_db", "private_db") and best_ret is not None and hurdle is not None:
        gap = round(best_ret - hurdle, 2)
        if gap <= -1.0:
            add_insight(
                "performance",
                "high" if gap <= -1.75 else "medium",
                f"Trailing internal return hurdle by {abs(gap)*100:.0f} bps/yr ({best_ret:.1f}% vs {hurdle:.1f}%)",
                f"Multi-year investment return ({best_ret:.2f}%) is falling short of the plan's {hurdle:.2f}% assumed return / EROA — creating funding pressure and openness to OCIO alpha.",
                metric_value=best_ret,
                peer_median=hurdle,
                delta=gap,
            )

    # Insurance Net Investment Yield vs peer median
    if seg == "insurance":
        yld = profile.get("net_inv_yield_pct")
        peer_yld = peer_bench.get("median_net_inv_yield_pct")
        if yld is not None and peer_yld is not None:
            dy = round(yld - peer_yld, 2)
            if dy <= -0.45:
                add_insight(
                    "performance",
                    "high" if dy <= -0.90 else "medium",
                    f"General account yield lagging peers ({yld:.2f}% vs {peer_yld:.2f}%)",
                    f"Net investment yield of {yld:.2f}% trails US insurer peers ({peer_yld:.2f}%) by {abs(dy)*100:.0f} bps — strong book-yield enhancement angle.",
                    metric_value=yld,
                    peer_median=peer_yld,
                    delta=dy,
                )

    # Consecutive negative / weak years or significant multi-year AUM shrinkage
    neg_years = [yr for yr, r in hist_rets[-3:] if r < 0]
    if len(neg_years) >= 2:
        add_insight(
            "performance",
            "high",
            f"Multi-year drawdown: negative returns in {len(neg_years)} of last 3 filings ({', '.join(map(str, neg_years))})",
            f"Repeated negative investment years ({', '.join(f'{y}: {r:+.1f}%' for y, r in hist_rets[-3:])}) elevate Investment Committee scrutiny on current advisors.",
            metric_value=float(len(neg_years)),
        )

    # ── 2. FEES HIGHER THAN PEER GROUP OR ESCALATING ─────────────────────────
    fee_bps = profile.get("estimated_fee_bps")
    peer_fee = peer_bench.get("median_fee_bps")
    if fee_bps is not None and peer_fee is not None and fee_bps > 0:
        fee_delta = round(fee_bps - peer_fee, 1)
        ratio = fee_bps / peer_fee if peer_fee > 0 else 1.0
        if ratio >= 1.25 and fee_delta >= 6.0:
            sev = "high" if (ratio >= 1.5 or fee_delta >= 15.0) else "medium"
            src_note = "peer median" if peer_bench.get("fee_benchmark_source") == "peer_cohort" else "segment benchmark"
            add_insight(
                "fees",
                sev,
                f"Paying {fee_delta:+.1f} bps above {src_note} ({fee_bps:.1f} vs {peer_fee:.1f} bps)",
                f"Disclosed annual investment fees of {fee_bps:.1f} bps ({(profile.get('total_fees_usd') or 0)/1e6:.2f}M/yr) are {(ratio-1)*100:.0f}% above the {seg.replace('_', ' ')} {src_note} — clear fee-compression & consolidation pitch.",
                metric_value=fee_bps,
                peer_median=peer_fee,
                delta=fee_delta,
            )

    hist_fees = [(int(h["year"]), float(h["fee_bps"])) for h in hist if h.get("fee_bps") and float(h["fee_bps"]) > 0]
    if len(hist_fees) >= 2:
        f_start_yr, f_start = hist_fees[0]
        f_end_yr, f_end = hist_fees[-1]
        if f_start > 0 and (f_end - f_start) >= 5.0 and (f_end / f_start) >= 1.20:
            add_insight(
                "fees",
                "medium",
                f"Fee load climbed +{f_end - f_start:.1f} bps ({f_start:.1f} → {f_end:.1f} bps, {f_start_yr}–{f_end_yr})",
                f"Observed investment fee load rose {((f_end/f_start)-1)*100:.0f}% over {f_end_yr - f_start_yr} filing years without corresponding consolidation.",
                metric_value=f_end,
                peer_median=f_start,
                delta=round(f_end - f_start, 1),
            )

    # ── 3. FREQUENT PROVIDER SWITCHING / ACTIVE CHURN ────────────────────────
    ocio_sw = prov_stats["ocio_switches"]
    cons_sw = prov_stats["consultant_switches"]
    mgr_adds = prov_stats["manager_additions"]
    mgr_drops = prov_stats["manager_removals"]

    if ocio_sw or cons_sw:
        all_sw = ocio_sw + cons_sw
        latest_sw = all_sw[-1]
        role_lbl = "OCIO" if ocio_sw else "Investment consultant"
        add_insight(
            "provider_churn",
            "high",
            f"{role_lbl} switched in {latest_sw['year']}: {latest_sw['from']} → {latest_sw['to']}",
            f"Historical filings ({yrs_str}) show {len(all_sw)} primary advisor switch(es), demonstrating active committee willingness to replace incumbents.",
            metric_value=float(len(all_sw)),
        )

    mgr_churn = len(mgr_adds) + len(mgr_drops)
    if mgr_churn >= 3:
        sev = "high" if mgr_churn >= 6 else "medium"
        add_names = ", ".join(x["firm"] for x in mgr_adds[-3:])
        drop_names = ", ".join(x["firm"] for x in mgr_drops[-3:])
        detail_parts = []
        if add_names:
            detail_parts.append(f"Added: {add_names}")
        if drop_names:
            detail_parts.append(f"Dropped: {drop_names}")
        add_insight(
            "provider_churn",
            sev,
            f"Active manager switcher: {mgr_churn} roster changes across {yrs_str} (+{len(mgr_adds)} / -{len(mgr_drops)})",
            f"Multi-year Schedule C / filing roster shows recurring manager turnover ({'; '.join(detail_parts)}). High turnover indicates governance fatigue or ongoing restructuring.",
            metric_value=float(mgr_churn),
        )

    # ── 4. STALE / LONG INCUMBENT TENURE (RFP REVIEW WINDOW) ─────────────────
    ocio_ten = prov_stats["ocio_tenure_years"] or (int(profile["ocio_tenure_years"]) if profile.get("ocio_tenure_years") else None)
    cons_ten = prov_stats["consultant_tenure_years"] or (int(profile["consultant_tenure_years"]) if profile.get("consultant_tenure_years") else None)

    if profile.get("current_ocio") and ocio_ten is not None and ocio_ten >= 4:
        sev = "high" if ocio_ten >= 6 else "medium"
        add_insight(
            "tenure_stale",
            sev,
            f"Incumbent OCIO ({profile['current_ocio']}) in seat ≥{ocio_ten} consecutive filings",
            f"Verified across {ocio_ten} consecutive filing years ({yrs_str}) — sits in the standard 5-year institutional fiduciary RFP review window.",
            metric_value=float(ocio_ten),
            peer_median=5.0,
        )
    elif profile.get("investment_consultant") and cons_ten is not None and cons_ten >= 4:
        sev = "high" if cons_ten >= 6 else "medium"
        add_insight(
            "tenure_stale",
            sev,
            f"Consultant ({profile['investment_consultant']}) in seat ≥{cons_ten} consecutive filings — no OCIO",
            f"Non-discretionary consultant verified across {cons_ten} consecutive years ({yrs_str}). Long consultant tenure with no OCIO is a classic conversion trigger.",
            metric_value=float(cons_ten),
            peer_median=5.0,
        )

    # ── 5. FUNDING / LDI / SPENDING INFLECTION ───────────────────────────────
    hist_fnd = [(int(h["year"]), float(h["funded_ratio_pct"])) for h in hist if h.get("funded_ratio_pct") is not None]
    cur_fnd = profile.get("funded_ratio_pct") or (hist_fnd[-1][1] if hist_fnd else None)
    if seg in ("public_db", "private_db") and cur_fnd is not None:
        fnd_delta = round(hist_fnd[-1][1] - hist_fnd[0][1], 1) if len(hist_fnd) >= 2 else None
        if 90.0 <= cur_fnd <= 108.0:
            delta_txt = f" ({fnd_delta:+.1f} pts since {hist_fnd[0][0]})" if fnd_delta is not None else ""
            add_insight(
                "funding_inflection",
                "high" if (fnd_delta is not None and fnd_delta >= 5.0) else "medium",
                f"DB LDI / hibernation zone: {cur_fnd:.1f}% funded{delta_txt}",
                f"Funded status sits in the 90–108% inflection band where corporate/public sponsors lock in gains via LDI glidepath OCIO or partial PRT.",
                metric_value=cur_fnd,
                peer_median=peer_bench.get("median_funded_pct"),
                delta=fnd_delta,
            )
        elif fnd_delta is not None and fnd_delta <= -5.0:
            add_insight(
                "funding_inflection",
                "high",
                f"Funded status deteriorated {fnd_delta:.1f} pts ({hist_fnd[0][1]:.1f}% → {cur_fnd:.1f}%)",
                f"Multi-year funding slippage from {hist_fnd[0][0]} to {hist_fnd[-1][0]} increases pressure on the investment committee to upgrade portfolio governance.",
                metric_value=cur_fnd,
                peer_median=hist_fnd[0][1],
                delta=fnd_delta,
            )

    if seg == "endowment_foundation" and profile.get("spending_rate_pct") is not None:
        sp = float(profile["spending_rate_pct"])
        if sp >= 5.8:
            add_insight(
                "funding_inflection",
                "medium",
                f"Elevated endowment spending rate ({sp:.1f}% vs ~4.8% peer norm)",
                f"High distribution burden ({sp:.2f}%/yr) requires stronger net multi-asset returns to preserve real corpus.",
                metric_value=sp,
                peer_median=peer_bench.get("median_spending_pct") or 4.8,
                delta=round(sp - (peer_bench.get("median_spending_pct") or 4.8), 2),
            )

    # ── 6. ALLOCATION & COMPLEXITY GAP ───────────────────────────────────────
    mgr_cnt = len(profile.get("incumbent_managers") or [])
    ap = _alts_pct(profile.get("asset_allocation"))
    if not profile.get("current_ocio") and (mgr_cnt >= 6 or (ap is not None and ap >= 25.0)):
        add_insight(
            "allocation_gap",
            "medium",
            f"Unconsolidated multi-manager complexity ({mgr_cnt} providers{f', {ap:.0f}% alts' if ap else ''}) without OCIO",
            f"Managing {mgr_cnt} separate mandates with no total-portfolio OCIO creates operational drag, rebalancing lag, and fee leakage.",
            metric_value=float(mgr_cnt),
        )

    cash_pct = float((profile.get("asset_allocation") or {}).get("cash_other") or 0.0)
    if cash_pct >= 10.0:
        add_insight(
            "allocation_gap",
            "medium",
            f"Elevated cash drag: {cash_pct:.1f}% held in cash/short-term",
            f"Double-digit uninvested cash ({cash_pct:.1f}%) weighs on long-term compounding relative to institutional multi-asset peers.",
            metric_value=cash_pct,
            peer_median=3.0,
            delta=round(cash_pct - 3.0, 1),
        )

    return insights, {
        **prov_stats,
        "return_3yr_ann_pct": ann_3yr,
        "return_5yr_ann_pct": ann_5yr,
    }
