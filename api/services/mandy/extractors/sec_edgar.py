from __future__ import annotations

import html as html_lib
import re
from typing import Any, Dict, List, Optional, Tuple

from services.mandy.extractors.classification import (
    _merge_history_year,
    extract_allocation_from_prose,
)
from services.mandy.models import (
    ContactRecord,
    INSURANCE_OCIOS,
    IntelProfileRecord,
    SINGLE_SLEEVE_MANAGERS,
    match_known_firms,
)
from services.mandy.utils import safe_float


class SECEdgarExtractorMixin:
    """SEC EDGAR 10-K XBRL + footnote extraction for Corporate DB & Public Insurers."""

    def _fetch_sec_10k_footnote_history(
        self, cik: str, keywords: Tuple[str, ...], max_filings: int = 3
    ) -> List[Tuple[int, str, str]]:
        cik_pad = cik.zfill(10)
        sub_url = f"https://data.sec.gov/submissions/CIK{cik_pad}.json"
        out: List[Tuple[int, str, str]] = []
        try:
            r = self.http.get(sub_url, timeout=20)
            if r.status_code != 200:
                return out
            recent = (r.json().get("filings") or {}).get("recent") or {}
            forms = recent.get("form") or []
            accns = recent.get("accessionNumber") or []
            docs = recent.get("primaryDocument") or []
            rdates = recent.get("reportDate") or recent.get("filingDate") or []

            targets: List[Tuple[int, str]] = []
            for form, accn, doc, rdt in zip(forms, accns, docs, rdates):
                if form == "10-K" and accn and doc:
                    yr = int(rdt[:4]) if rdt and len(rdt) >= 4 and rdt[:4].isdigit() else 0
                    doc_url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accn.replace('-', '')}/{doc}"
                    targets.append((yr, doc_url))
                    if len(targets) >= max_filings:
                        break

            for yr, doc_url in targets:
                r_doc = self.http.get(doc_url, timeout=30)
                if r_doc.status_code != 200:
                    continue
                text = re.sub(r"<[^>]+>", " ", r_doc.text)
                text = html_lib.unescape(re.sub(r"\s+", " ", text))
                windows: List[str] = []
                low = text.lower()
                for kw in keywords:
                    pos = 0
                    for _ in range(3):
                        idx = low.find(kw.lower(), pos)
                        if idx == -1:
                            break
                        windows.append(text[max(0, idx - 400) : min(len(text), idx + 3500)])
                        pos = idx + 3500
                        if len(windows) >= 4:
                            break
                    if len(windows) >= 4:
                        break
                if windows:
                    out.append((yr, "\n...\n".join(windows), doc_url))
        except Exception:
            pass
        return out

    def _fetch_sec_10k_footnote_text(
        self, cik: str, keywords: Tuple[str, ...]
    ) -> Tuple[Optional[str], Optional[str]]:
        res = self._fetch_sec_10k_footnote_history(cik, keywords, max_filings=1)
        return (res[0][1], res[0][2]) if res else (None, None)

    def _extract_sec_db_facts(
        self, cik: str, profile: IntelProfileRecord, parse_10k_footnotes: bool = True
    ) -> None:
        url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik.zfill(10)}.json"
        resp = self.http.get(url, timeout=25)
        if resp.status_code == 200:
            us_gaap = (resp.json().get("facts") or {}).get("us-gaap") or {}

            def _annual_series(tag: str, unit: str = "USD", max_yrs: int = 6) -> Dict[int, float]:
                items = ((us_gaap.get(tag) or {}).get("units") or {}).get(unit) or []
                ten_k = [x for x in items if x.get("form") in ("10-K", "10-K/A")] or items
                by_yr: Dict[int, Tuple[str, float]] = {}
                for x in ten_k:
                    end = x.get("end") or ""
                    filed = x.get("filed") or ""
                    v = safe_float(x.get("val"))
                    if v is None or len(end) < 4 or not end[:4].isdigit():
                        continue
                    st = x.get("start")
                    if st and len(st) >= 10 and len(end) >= 10:
                        try:
                            if int(end[:4]) == int(st[:4]) and int(end[5:7]) - int(st[5:7]) < 9:
                                continue
                        except Exception:
                            pass
                    yr = int(end[:4])
                    if yr not in by_yr or filed > by_yr[yr][0]:
                        by_yr[yr] = (filed, v)
                sorted_yrs = sorted(by_yr.keys(), reverse=True)[:max_yrs]
                return {y: by_yr[y][1] for y in sorted_yrs}

            fv_s = _annual_series("DefinedBenefitPlanFairValueOfPlanAssets", "USD")
            pbo_s = _annual_series("DefinedBenefitPlanBenefitObligation", "USD")
            act_ret_s = _annual_series("DefinedBenefitPlanActualReturnOnPlanAssets", "USD")
            disc_s = _annual_series("DefinedBenefitPlanAssumptionsUsedCalculatingBenefitObligationDiscountRate", "pure")
            eroa_s = _annual_series("DefinedBenefitPlanAssumptionsUsedCalculatingNetPeriodicBenefitCostExpectedLongTermReturnOnAssets", "pure")

            all_yrs = sorted(set(fv_s) | set(pbo_s) | set(act_ret_s))
            for yr in all_yrs:
                fv_v = fv_s.get(yr)
                pbo_v = pbo_s.get(yr)
                fnd_v = round((fv_v / pbo_v) * 100.0, 2) if (fv_v and pbo_v and pbo_v > 0) else None
                prev_fv = fv_s.get(yr - 1) or fv_v
                ret_usd = act_ret_s.get(yr)
                ret_pct = round((ret_usd / prev_fv) * 100.0, 2) if (ret_usd is not None and prev_fv and prev_fv > 0) else None
                if ret_pct is not None and not (-55.0 < ret_pct < 75.0):
                    ret_pct = None
                disc_v = disc_s.get(yr)
                disc_pct = round(disc_v * 100.0 if disc_v < 1 else disc_v, 2) if disc_v is not None else None
                _merge_history_year(
                    profile.historical_filings,
                    yr,
                    {
                        "aum_usd": fv_v,
                        "funded_ratio_pct": fnd_v,
                        "return_pct": ret_pct,
                        "discount_rate_pct": disc_pct,
                        "source": f"SEC 10-K XBRL ({yr})",
                    },
                )

            if fv_s and pbo_s:
                latest_yr = max(set(fv_s) & set(pbo_s)) if (set(fv_s) & set(pbo_s)) else None
                if latest_yr and pbo_s[latest_yr] > 0 and profile.funded_ratio_pct is None:
                    profile.funded_ratio_pct = round((fv_s[latest_yr] / pbo_s[latest_yr]) * 100.0, 2)
                    profile.citations.append(
                        {
                            "field": "funded_ratio",
                            "value": f"{profile.funded_ratio_pct}% ({len(all_yrs)}-yr 10-K XBRL series)",
                            "source": f"SEC 10-K XBRL ({latest_yr})",
                            "url": f"https://www.sec.gov/edgar/browse/?CIK={cik}",
                            "confidence": 0.98,
                        }
                    )
            if disc_s and profile.discount_rate_pct is None:
                d0 = disc_s[max(disc_s)]
                profile.discount_rate_pct = round(d0 * 100.0 if d0 < 1 else d0, 2)
            if eroa_s and profile.eroa_pct is None:
                e0 = eroa_s[max(eroa_s)]
                profile.eroa_pct = round(e0 * 100.0 if e0 < 1 else e0, 2)

        if parse_10k_footnotes:
            alloc = profile.asset_allocation or {}
            needs_lookthrough = (not alloc) or (alloc.get("pooled_funds_master_trust", 0) >= 60.0)
            fn_hist = self._fetch_sec_10k_footnote_history(
                cik, ("target allocation", "plan assets", "defined benefit pension"), max_filings=3
            )
            for idx_f, (f_yr, fn_text, doc_url) in enumerate(fn_hist):
                if idx_f == 0 and needs_lookthrough:
                    parsed_alloc = extract_allocation_from_prose(fn_text)
                    if parsed_alloc:
                        profile.asset_allocation = parsed_alloc
                        profile.allocation_as_of = str(f_yr or "10-K")
                        profile.citations.append(
                            {
                                "field": "asset_allocation_10k_lookthrough",
                                "value": str(parsed_alloc),
                                "source": f"SEC 10-K Pension Footnote ({f_yr})",
                                "url": doc_url,
                                "confidence": 0.88,
                            }
                        )
                firms = match_known_firms(fn_text)
                if f_yr and firms:
                    _merge_history_year(
                        profile.historical_filings,
                        f_yr,
                        {"managers": firms, "source": f"SEC 10-K ({f_yr})"},
                    )
                if idx_f == 0:
                    for firm in firms:
                        if not any(m.get("name") == firm for m in profile.incumbent_managers):
                            profile.incumbent_managers.append(
                                {
                                    "name": firm,
                                    "raw_name": firm,
                                    "role": "manager",
                                    "service_desc": f"Disclosed in SEC 10-K Pension Footnote ({f_yr})",
                                    "fee_usd": None,
                                    "source": f"SEC 10-K ({f_yr})",
                                }
                            )

    def _extract_insurance(
        self,
        inst: Dict[str, Any],
        profile: IntelProfileRecord,
        contacts: List[ContactRecord],
        download_990_xml: bool = True,
        parse_10k_footnotes: bool = True,
        history_years: int = 3,
    ) -> None:
        if inst.get("ein") and not inst.get("cik"):
            self._extract_ef_institution(
                inst,
                profile,
                contacts,
                download_990_xml=download_990_xml,
                history_years=history_years,
            )
            return

        cik = inst.get("cik")
        if not cik:
            return
        url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik.zfill(10)}.json"
        resp = self.http.get(url, timeout=25)
        if resp.status_code == 200:
            us_gaap = (resp.json().get("facts") or {}).get("us-gaap") or {}

            def _annual_usd(*tags: str, max_yrs: int = 6) -> Dict[int, float]:
                for t in tags:
                    items = ((us_gaap.get(t) or {}).get("units") or {}).get("USD") or []
                    if not items:
                        continue
                    ten_k = [x for x in items if x.get("form") in ("10-K", "10-K/A")] or items
                    by_yr: Dict[int, Tuple[str, float]] = {}
                    for x in ten_k:
                        end = x.get("end") or ""
                        filed = x.get("filed") or ""
                        v = safe_float(x.get("val"))
                        if v is None or v <= 0 or len(end) < 4 or not end[:4].isdigit():
                            continue
                        st = x.get("start")
                        if st and len(st) >= 10 and len(end) >= 10:
                            try:
                                if int(end[:4]) == int(st[:4]) and int(end[5:7]) - int(st[5:7]) < 9:
                                    continue
                            except Exception:
                                pass
                        yr = int(end[:4])
                        if yr not in by_yr or filed > by_yr[yr][0]:
                            by_yr[yr] = (filed, v)
                    if by_yr:
                        yrs = sorted(by_yr.keys(), reverse=True)[:max_yrs]
                        return {y: by_yr[y][1] for y in yrs}
                return {}

            fm_s = _annual_usd("AvailableForSaleSecuritiesDebtSecurities", "MarketableSecuritiesFixedMaturities", "DebtSecuritiesAvailableForSaleExcludingAccruedInterest")
            eq_s = _annual_usd("EquitySecuritiesFvNi", "MarketableEquitySecurities", "EquitySecuritiesWithoutReadilyDeterminableFairValueAmount")
            st_s = _annual_usd("ShortTermInvestments", "CashAndCashEquivalentsAtCarryingValue")
            oth_s = _annual_usd("OtherInvestments", "OtherLongTermInvestments")
            nii_s = _annual_usd("NetInvestmentIncome", "InvestmentIncomeNet")
            tot_s = _annual_usd("Investments")

            all_yrs = sorted(set(tot_s) | set(fm_s) | set(nii_s))
            for yr in all_yrs:
                base_tot = (fm_s.get(yr) or 0.0) + (eq_s.get(yr) or 0.0) + (st_s.get(yr) or 0.0) + (oth_s.get(yr) or 0.0)
                aum_yr = tot_s.get(yr) or (base_tot if base_tot > 0 else None)
                nii_yr = nii_s.get(yr)
                yld_yr = round((nii_yr / aum_yr) * 100.0, 2) if (nii_yr and aum_yr and aum_yr > 0) else None
                _merge_history_year(
                    profile.historical_filings,
                    yr,
                    {
                        "aum_usd": aum_yr,
                        "net_inv_yield_pct": yld_yr,
                        "return_pct": yld_yr,
                        "source": f"SEC 10-K XBRL ({yr})",
                    },
                )

            if all_yrs:
                ly = all_yrs[-1]
                base_total = (fm_s.get(ly) or 0.0) + (eq_s.get(ly) or 0.0) + (st_s.get(ly) or 0.0) + (oth_s.get(ly) or 0.0)
                if base_total > 0:
                    alloc = {
                        "fixed_income": round((fm_s.get(ly) or 0.0) / base_total * 100.0, 1),
                        "public_equity": round((eq_s.get(ly) or 0.0) / base_total * 100.0, 1),
                        "private_equity_alts": round((oth_s.get(ly) or 0.0) / base_total * 100.0, 1),
                        "cash_other": round((st_s.get(ly) or 0.0) / base_total * 100.0, 1),
                    }
                    profile.asset_allocation = {k: v for k, v in alloc.items() if v > 0}
                    profile.allocation_as_of = str(ly)

                denom = tot_s.get(ly) or base_total or inst.get("aum_usd") or 0.0
                if nii_s.get(ly) and denom > 0:
                    profile.net_inv_yield_pct = round((nii_s[ly] / denom) * 100.0, 2)
                    profile.citations.append(
                        {
                            "field": "general_account_yield",
                            "value": f"Net Investment Yield {profile.net_inv_yield_pct}% ({len(all_yrs)}-yr 10-K XBRL series)",
                            "source": f"SEC 10-K XBRL ({ly})",
                            "url": f"https://www.sec.gov/edgar/browse/?CIK={cik}",
                            "confidence": 0.95,
                        }
                    )

        if parse_10k_footnotes:
            fn_hist = self._fetch_sec_10k_footnote_history(
                cik, ("investment manager", "external investment", "asset manager", "investment advisory"), max_filings=3
            )
            for idx_f, (f_yr, fn_text, doc_url) in enumerate(fn_hist):
                firms = match_known_firms(fn_text)
                if f_yr and firms:
                    _merge_history_year(
                        profile.historical_filings,
                        f_yr,
                        {"managers": firms, "source": f"SEC 10-K ({f_yr})"},
                    )
                if idx_f == 0:
                    # Only promote to total-account OCIO if a single core insurance OCIO is cited
                    # or explicit OCIO context exists, rather than tagging sleeve bond managers.
                    has_ocio_phrase = any(
                        p in fn_text.lower()
                        for p in ("outsourced cio", "ocio", "entire investment portfolio", "general account management agreement")
                    )
                    for firm in firms:
                        is_ocio_candidate = (
                            firm in INSURANCE_OCIOS
                            and firm not in SINGLE_SLEEVE_MANAGERS
                            and (len(firms) <= 2 or has_ocio_phrase)
                        )
                        role = "ocio" if is_ocio_candidate else "manager"
                        if is_ocio_candidate and not profile.current_ocio:
                            profile.current_ocio = firm
                            profile.ocio_source = f"SEC 10-K Investments Disclosure ({f_yr})"
                        if not any(m.get("name") == firm for m in profile.incumbent_managers):
                            profile.incumbent_managers.append(
                                {
                                    "name": firm,
                                    "raw_name": firm,
                                    "role": role,
                                    "service_desc": f"Disclosed in SEC 10-K Investments section ({f_yr})",
                                    "fee_usd": None,
                                    "source": f"SEC 10-K ({f_yr})",
                                }
                            )
                            profile.citations.append(
                                {
                                    "field": "external_insurance_manager",
                                    "value": firm,
                                    "source": f"SEC 10-K Investments Disclosure ({f_yr})",
                                    "url": doc_url,
                                    "confidence": 0.90,
                                }
                            )
