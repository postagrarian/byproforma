from __future__ import annotations

from typing import Any, Dict, List

from services.mandy.extractors.classification import _merge_history_year
from services.mandy.models import IntelProfileRecord, match_known_firms
from services.mandy.utils import clean_org_name, safe_float, safe_int


class PPDExtractorMixin:
    """Boston College CRR Public Plans Data 10-year extraction."""

    def _load_ppd_10yr_cache(self) -> Dict[str, List[Dict[str, Any]]]:
        with self._ppd_lock:
            if self._ppd_bulk_cache is not None:
                return self._ppd_bulk_cache
            url = "https://publicplansdata.org/api/"
            params = {
                "q": "QVariables",
                "variables": "PlanName,fy,MktAssets_net,ActFundedRatio_GASB,InvestmentReturn_1yr,InvestmentReturnAssumption_GASB,InvestmentConsultantName,EQTotal_Fee,FITotal_Fee,PETotal_Fee,AltMiscTotal_Fee,CashTotal_Fee",
                "filterfystart": "2016",
                "filterfyend": "2025",
                "format": "json",
            }
            cache: Dict[str, Dict[int, Dict[str, Any]]] = {}
            try:
                resp = self.http.get(url, params=params, timeout=60)
                if resp.status_code == 200:
                    payload = resp.json()
                    for r in (payload[1:] if isinstance(payload, list) and len(payload) > 1 else []):
                        pk = (r.get("PlanName") or "").strip()
                        fy = safe_int(r.get("fy"))
                        if not pk or not fy:
                            continue
                        snap = cache.setdefault(pk, {}).setdefault(fy, {"year": fy, "source": f"PPD FY{fy}"})
                        mk = safe_float(r.get("MktAssets_net"))
                        if mk is not None:
                            snap["aum_usd"] = round(mk * 1000.0, 2)
                        fnd = safe_float(r.get("ActFundedRatio_GASB"))
                        if fnd is not None:
                            snap["funded_ratio_pct"] = round(fnd * 100.0 if fnd <= 3.0 else fnd, 2)
                        r1 = safe_float(r.get("InvestmentReturn_1yr"))
                        if r1 is not None:
                            snap["return_pct"] = round(r1 * 100.0 if abs(r1) <= 1.0 else r1, 2)
                        disc = safe_float(r.get("InvestmentReturnAssumption_GASB"))
                        if disc is not None:
                            snap["discount_rate_pct"] = round(disc * 100.0 if disc <= 0.5 else disc, 2)
                        cons = (r.get("InvestmentConsultantName") or "").strip()
                        if cons and not cons.startswith("#") and cons.lower() not in (
                            "none", "n/a", "internal", "self", "other", "unknown", "#ref!", "#n/a"
                        ):
                            snap["consultant_raw"] = cons
                        fp = [
                            safe_float(r.get(k))
                            for k in ("EQTotal_Fee", "FITotal_Fee", "PETotal_Fee", "AltMiscTotal_Fee", "CashTotal_Fee")
                        ]
                        fv = [x for x in fp if x is not None and x > 0]
                        if fv and mk and mk > 0:
                            tf = sum(fv) * 1000.0
                            snap["fee_usd"] = round(tf, 2)
                            snap["fee_bps"] = round(tf / (mk * 1000.0) * 10000.0, 1)
            except Exception:
                pass
            self._ppd_bulk_cache = {
                pk: [v for _, v in sorted(yr_map.items()) if len(v) > 2]
                for pk, yr_map in cache.items()
            }
            return self._ppd_bulk_cache

    def _extract_public_db(self, inst: Dict[str, Any], profile: IntelProfileRecord) -> None:
        meta = inst.get("raw_meta") or {}
        fy = inst.get("aum_as_of_year")
        ppd_url = "https://publicplansdata.org/public-plans-database/"

        cons_raw = (meta.get("InvestmentConsultantName") or "").strip()
        if cons_raw and not cons_raw.startswith("#") and cons_raw.lower() not in (
            "none", "n/a", "internal", "self", "other", "unknown", "#ref!", "#n/a"
        ):
            matched = match_known_firms(cons_raw)
            canon = matched[0] if matched else clean_org_name(cons_raw)
            profile.investment_consultant = canon
            profile.consultant_source = f"Public Plans Data (FY{fy})"
            profile.citations.append(
                {
                    "field": "investment_consultant",
                    "value": canon,
                    "source": f"Public Plans Data (FY{fy})",
                    "url": ppd_url,
                    "confidence": 0.95,
                }
            )

        funded = safe_float(meta.get("ActFundedRatio_GASB"))
        if funded is not None:
            profile.funded_ratio_pct = round(funded * 100.0 if funded <= 3.0 else funded, 2)

        disc = safe_float(meta.get("InvestmentReturnAssumption_GASB"))
        if disc is not None:
            profile.discount_rate_pct = round(disc * 100.0 if disc <= 0.5 else disc, 2)
            profile.eroa_pct = profile.discount_rate_pct

        for src_k, dst_k in (
            ("InvestmentReturn_1yr", "return_1yr_pct"),
            ("InvestmentReturn_5yr", "return_5yr_pct"),
            ("InvestmentReturn_10yr", "return_10yr_pct"),
        ):
            v = safe_float(meta.get(src_k))
            if v is not None:
                setattr(profile, dst_k, round(v * 100.0 if abs(v) <= 1.0 else v, 2))

        eq = safe_float(meta.get("EQTotal_Actl")) or 0.0
        fi = safe_float(meta.get("FITotal_Actl")) or 0.0
        pe = safe_float(meta.get("PETotal_Actl")) or 0.0
        hf = safe_float(meta.get("Hedge_Actl")) or 0.0
        pd_val = safe_float(meta.get("PrivateDebt_Actl")) or 0.0
        re_val = (
            (safe_float(meta.get("RECore_Actl")) or 0.0)
            + (safe_float(meta.get("REIT_Actl")) or 0.0)
            + (safe_float(meta.get("REMisc_Actl")) or 0.0)
            + (safe_float(meta.get("COMDTotal_Actl")) or 0.0)
        )
        cash_other = (safe_float(meta.get("CashTotal_Actl")) or 0.0) + (safe_float(meta.get("AltMiscTotal_Actl")) or 0.0)
        total_w = eq + fi + pe + hf + pd_val + re_val + cash_other
        if total_w > 0.05:
            scale = 100.0 if total_w <= 1.5 else 1.0
            alloc = {
                "public_equity": round(eq * scale, 1),
                "fixed_income": round(fi * scale, 1),
                "private_equity": round(pe * scale, 1),
                "real_assets": round(re_val * scale, 1),
                "hedge_funds": round(hf * scale, 1),
                "private_credit": round(pd_val * scale, 1),
                "cash_other": round(cash_other * scale, 1),
            }
            profile.asset_allocation = {k: v for k, v in alloc.items() if v > 0}
            profile.allocation_as_of = str(fy) if fy else None

        fee_parts = [
            safe_float(meta.get(k))
            for k in ("EQTotal_Fee", "FITotal_Fee", "PETotal_Fee", "AltMiscTotal_Fee", "CashTotal_Fee")
        ]
        fee_vals = [x for x in fee_parts if x is not None and x > 0]
        if fee_vals:
            total_fees = sum(fee_vals) * 1000.0
            profile.total_fees_usd = total_fees
            if inst.get("aum_usd"):
                profile.estimated_fee_bps = round(total_fees / inst["aum_usd"] * 10000.0, 1)

        ppd_hist = meta.get("ppd_history")
        if not ppd_hist and inst.get("ppd_id"):
            ppd_hist = self._load_ppd_10yr_cache().get(inst["ppd_id"], [])
        for h in ppd_hist or []:
            yr = safe_int(h.get("year"))
            if not yr:
                continue
            cons_c = None
            raw_c = h.get("consultant_raw") or h.get("consultant")
            if raw_c:
                m = match_known_firms(raw_c)
                cons_c = m[0] if m else clean_org_name(raw_c)
            _merge_history_year(
                profile.historical_filings,
                yr,
                {
                    "aum_usd": h.get("aum_usd"),
                    "funded_ratio_pct": h.get("funded_ratio_pct"),
                    "return_pct": h.get("return_pct"),
                    "discount_rate_pct": h.get("discount_rate_pct"),
                    "consultant": cons_c,
                    "fee_usd": h.get("fee_usd"),
                    "fee_bps": h.get("fee_bps"),
                    "source": h.get("source") or f"PPD FY{yr}",
                },
            )
