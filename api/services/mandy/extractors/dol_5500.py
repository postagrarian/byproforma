from __future__ import annotations

import csv
import io
import re
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from services.mandy.base import CACHE_DIR
from services.mandy.extractors.classification import _classify_provider, _merge_history_year
from services.mandy.models import IntelProfileRecord
from services.mandy.utils import clean_org_name, safe_float, safe_int


class DOL5500ExtractorMixin:
    """Multi-year DOL EFAST2 Form 5500 + Schedules C, H, SB extraction."""

    def _download_dol_file(
        self, stem: str, year: int = 2025, fallback_prev: bool = True
    ) -> Optional[Path]:
        years_to_try = (year, year - 1) if fallback_prev else (year,)
        for yr in years_to_try:
            fname = f"{stem}_{yr}_Latest.zip"
            p = CACHE_DIR / fname
            url = f"https://askebsa.dol.gov/FOIA%20Files/{yr}/Latest/{fname}"
            res = self.http.download_to_cache(url, p, timeout=180)
            if res and res.exists():
                return res
        return None

    def _load_dol_sch_c(
        self,
        year: int = 2025,
        target_acks: Optional[Set[str]] = None,
        fallback_prev: bool = True,
    ) -> Dict[str, List[Dict[str, Any]]]:
        if year in self._dol_sch_c_cache and target_acks is None:
            return self._dol_sch_c_cache[year]

        codes_by_ack_row: Dict[Tuple[str, str], Set[str]] = {}
        codes_zip = self._download_dol_file("F_SCH_C_PART1_ITEM2_CODES", year=year, fallback_prev=fallback_prev)
        if codes_zip:
            with zipfile.ZipFile(codes_zip, "r") as zf:
                csv_names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
                if csv_names:
                    with zf.open(csv_names[0], "r") as raw_f:
                        rdr = csv.DictReader(io.TextIOWrapper(raw_f, encoding="utf-8", errors="replace", newline=""))
                        for row in rdr:
                            ack = row.get("ACK_ID")
                            if not ack or (target_acks is not None and ack not in target_acks):
                                continue
                            ro = (row.get("ROW_ORDER") or "").strip()
                            sc = (row.get("SERVICE_CODE") or "").strip()
                            if ro and sc:
                                codes_by_ack_row.setdefault((ack, ro), set()).add(sc)

        zip_path = self._download_dol_file("F_SCH_C_PART1_ITEM2", year=year, fallback_prev=fallback_prev)
        by_ack: Dict[str, List[Dict[str, Any]]] = {}
        if not zip_path:
            return by_ack

        with zipfile.ZipFile(zip_path, "r") as zf:
            csv_names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
            if not csv_names:
                return by_ack
            with zf.open(csv_names[0], "r") as raw_f:
                rdr = csv.DictReader(io.TextIOWrapper(raw_f, encoding="utf-8", errors="replace", newline=""))
                for row in rdr:
                    ack = row.get("ACK_ID")
                    if not ack or (target_acks is not None and ack not in target_acks):
                        continue
                    prov_name = (row.get("PROVIDER_OTHER_NAME") or "").strip()
                    if not prov_name:
                        continue
                    ro = (row.get("ROW_ORDER") or "").strip()
                    codes = set(codes_by_ack_row.get((ack, ro), set()))
                    inline_codes = (row.get("PROVIDER_OTHER_SRVC_CODES") or "").strip()
                    for c in re.findall(r"\d{2}", inline_codes):
                        codes.add(c)
                    direct = safe_float(row.get("PROVIDER_OTHER_DIRECT_COMP_AMT")) or 0.0
                    indirect = safe_float(row.get("PROV_OTHER_TOT_IND_COMP_AMT")) or 0.0
                    by_ack.setdefault(ack, []).append(
                        {
                            "name": prov_name,
                            "rel": (row.get("PROVIDER_OTHER_RELATION") or "").strip(),
                            "direct_comp": direct,
                            "indirect_comp": indirect,
                            "total_comp": direct + indirect,
                            "service_codes": sorted(codes),
                        }
                    )
        if target_acks is None:
            self._dol_sch_c_cache[year] = by_ack
        return by_ack

    def _load_dol_year_history(
        self, ein_pn_keys: Set[Tuple[str, str]], yr: int
    ) -> Dict[Tuple[str, str], Dict[str, Any]]:
        f5500_zip = self._download_dol_file("F_5500", year=yr, fallback_prev=False)
        if not f5500_zip:
            return {}

        ack_to_key: Dict[str, Tuple[str, str]] = {}
        with zipfile.ZipFile(f5500_zip, "r") as zf:
            csvs = [n for n in zf.namelist() if n.lower().endswith(".csv")]
            if csvs:
                with zf.open(csvs[0], "r") as raw_f:
                    for row in csv.DictReader(io.TextIOWrapper(raw_f, encoding="utf-8", errors="replace", newline="")):
                        ein = (row.get("SPONS_DFE_EIN") or "").strip().zfill(9)
                        pn = (row.get("SPONS_DFE_PN") or "").strip().zfill(3)
                        key = (ein, pn)
                        if key in ein_pn_keys and row.get("ACK_ID"):
                            ack_to_key[row["ACK_ID"]] = key
        if not ack_to_key:
            return {}
        target_acks = set(ack_to_key.keys())

        sch_h_stats: Dict[str, Dict[str, Any]] = {}
        sch_h_zip = self._download_dol_file("F_SCH_H", year=yr, fallback_prev=False)
        if sch_h_zip:
            with zipfile.ZipFile(sch_h_zip, "r") as zf:
                csvs = [n for n in zf.namelist() if n.lower().endswith(".csv")]
                if csvs:
                    with zf.open(csvs[0], "r") as raw_f:
                        for row in csv.DictReader(io.TextIOWrapper(raw_f, encoding="utf-8", errors="replace", newline="")):
                            ack = row.get("ACK_ID")
                            if ack not in target_acks:
                                continue
                            boy = safe_float(row.get("TOT_ASSETS_BOY_AMT"))
                            eoy = safe_float(row.get("TOT_ASSETS_EOY_AMT"))
                            tot_inc = safe_float(row.get("TOT_INCOME_AMT"))
                            contrib = safe_float(row.get("TOT_CONTRIB_AMT")) or 0.0
                            net_inv = (tot_inc - contrib) if tot_inc is not None else None
                            avg_aum = ((boy + eoy) / 2.0) if (boy and eoy) else (boy or eoy)
                            ret_pct = round((net_inv / avg_aum) * 100.0, 2) if (net_inv is not None and avg_aum and avg_aum > 0) else None
                            if ret_pct is not None and not (-55.0 < ret_pct < 75.0):
                                ret_pct = None
                            sch_h_stats[ack] = {
                                "aum_usd": eoy,
                                "return_pct": ret_pct,
                                "inv_mgmt_fees": safe_float(row.get("ADMIN_SRVC_INVST_MGMT_AMT")),
                            }

        sch_sb_stats: Dict[str, Dict[str, Any]] = {}
        sch_sb_zip = self._download_dol_file("F_SCH_SB", year=yr, fallback_prev=False)
        if sch_sb_zip:
            with zipfile.ZipFile(sch_sb_zip, "r") as zf:
                csvs = [n for n in zf.namelist() if n.lower().endswith(".csv")]
                if csvs:
                    with zf.open(csvs[0], "r") as raw_f:
                        for row in csv.DictReader(io.TextIOWrapper(raw_f, encoding="utf-8", errors="replace", newline="")):
                            ack = row.get("ACK_ID")
                            if ack not in target_acks:
                                continue
                            fp = safe_float(row.get("SB_FNDNG_TRGT_ATTNMT_PCT"))
                            if fp is None:
                                mv = safe_float(row.get("SB_CURR_MKT_VAL_ASSETS_AMT"))
                                ft = safe_float(row.get("SB_TOT_FNDNG_TRGT_AMT"))
                                fp = round(mv / ft * 100.0, 2) if (mv and ft and ft > 0) else None
                            sch_sb_stats[ack] = {
                                "funded_ratio_pct": round(fp, 2) if fp is not None else None,
                                "discount_rate_pct": safe_float(row.get("SB_EFF_INT_RATE_PRCNT")),
                            }

        sch_c_yr = self._load_dol_sch_c(year=yr, target_acks=target_acks, fallback_prev=False)
        out: Dict[Tuple[str, str], Dict[str, Any]] = {}

        for ack, key in ack_to_key.items():
            h_s = sch_h_stats.get(ack, {})
            sb_s = sch_sb_stats.get(ack, {})
            provs = sorted(sch_c_yr.get(ack) or [], key=lambda x: -(x.get("total_comp") or 0.0))

            classified: List[Tuple[str, str, Dict[str, Any], Set[str]]] = []
            total_c_fees = 0.0
            for p in provs[:30]:
                codes = set(p.get("service_codes") or [])
                role, canon = _classify_provider(p["name"], p.get("rel", ""), dol_codes=codes)
                if role == "other":
                    continue
                comp = p.get("total_comp") or 0.0
                total_c_fees += comp
                classified.append((role, canon, p, codes))

            non_cust = [c for c in classified if c[0] != "custodian"]
            has_cons = any(c[0] == "consultant" for c in non_cust)
            is_mm = len(non_cust) >= 5

            yr_ocio = None
            yr_cons = None
            yr_mgrs: List[str] = []
            for role, canon, p, _codes in classified:
                comp = p.get("total_comp") or 0.0
                rel_low = (p.get("rel") or "").lower()
                explicit_ocio = any(k in rel_low for k in ("ocio", "outsourced", "discretionary"))
                fee_share = (comp / total_c_fees) if total_c_fees > 0 else 0.0
                eff_role = role
                if role == "ocio" and is_mm and not explicit_ocio and (has_cons or fee_share < 0.50):
                    eff_role = "manager"
                if eff_role == "ocio" and not yr_ocio:
                    yr_ocio = canon
                elif eff_role == "consultant" and not yr_cons:
                    yr_cons = canon
                if eff_role != "custodian" and canon not in yr_mgrs:
                    yr_mgrs.append(canon)

            aum = h_s.get("aum_usd")
            fee_usd = total_c_fees if total_c_fees > 0 else h_s.get("inv_mgmt_fees")
            fee_bps = round(fee_usd / aum * 10000.0, 1) if (fee_usd and aum and aum > 0) else None

            out[key] = {
                "year": yr,
                "aum_usd": aum,
                "return_pct": h_s.get("return_pct"),
                "funded_ratio_pct": sb_s.get("funded_ratio_pct"),
                "discount_rate_pct": sb_s.get("discount_rate_pct"),
                "fee_usd": round(fee_usd, 2) if fee_usd else None,
                "fee_bps": fee_bps,
                "ocio": yr_ocio,
                "consultant": yr_cons,
                "managers": yr_mgrs,
                "source": f"DOL Form 5500 ({yr})",
            }
        return out

    def _load_dol_multi_year_history(
        self,
        ein_pn_keys: Set[Tuple[str, str]],
        years: Tuple[int, ...] = (2025, 2024, 2023, 2022),
    ) -> Dict[Tuple[str, str], List[Dict[str, Any]]]:
        """Parallel multi-year DOL Form 5500 sweep across years for target `(EIN, PLAN_NUM)` plans."""
        history_by_plan: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        if not ein_pn_keys or not years:
            return history_by_plan

        with ThreadPoolExecutor(max_workers=min(4, len(years))) as pool:
            futs = {pool.submit(self._load_dol_year_history, ein_pn_keys, yr): yr for yr in years}
            for fut in as_completed(futs):
                try:
                    yr_map = fut.result()
                except Exception:
                    continue
                for key, snap in yr_map.items():
                    history_by_plan.setdefault(key, []).append(snap)

        for rows in history_by_plan.values():
            rows.sort(key=lambda x: int(x.get("year") or 0))
        return history_by_plan

    def _extract_private_db(
        self,
        inst: Dict[str, Any],
        profile: IntelProfileRecord,
        sch_c_map: Optional[Dict[str, List[Dict[str, Any]]]] = None,
        dol_history_map: Optional[Dict[Tuple[str, str], List[Dict[str, Any]]]] = None,
        parse_10k_footnotes: bool = True,
    ) -> None:
        meta = inst.get("raw_meta") or {}
        fy = inst.get("aum_as_of_year")

        sch_h = meta.get("sch_h") or {}
        if sch_h:
            aum = sch_h.get("tot_assets_eoy") or inst.get("aum_usd") or 0.0
            if sch_h.get("inv_mgmt_fees"):
                profile.total_fees_usd = sch_h["inv_mgmt_fees"]
                if aum > 0:
                    profile.estimated_fee_bps = round(profile.total_fees_usd / aum * 10000.0, 1)

            eq = sch_h.get("corp_stock") or 0.0
            fi = (sch_h.get("govt_sec") or 0.0) + (sch_h.get("corp_debt") or 0.0)
            alts = (sch_h.get("partnership_jv") or 0.0) + (sch_h.get("other_inv") or 0.0)
            re_v = sch_h.get("real_estate") or 0.0
            pooled = (
                (sch_h.get("cct") or 0.0)
                + (sch_h.get("psa") or 0.0)
                + (sch_h.get("master_trust") or 0.0)
                + (sch_h.get("reg_inv_co") or 0.0)
            )
            cash = sch_h.get("cash") or 0.0
            tot = eq + fi + alts + re_v + pooled + cash
            if tot > 0:
                alloc = {
                    "public_equity": round(eq / tot * 100.0, 1),
                    "fixed_income": round(fi / tot * 100.0, 1),
                    "private_equity_alts": round(alts / tot * 100.0, 1),
                    "real_assets": round(re_v / tot * 100.0, 1),
                    "pooled_funds_master_trust": round(pooled / tot * 100.0, 1),
                    "cash_other": round(cash / tot * 100.0, 1),
                }
                profile.asset_allocation = {k: v for k, v in alloc.items() if v > 0}
                profile.allocation_as_of = str(fy) if fy else None

        sch_sb = meta.get("sch_sb") or {}
        if sch_sb:
            if sch_sb.get("funding_target_pct") is not None:
                profile.funded_ratio_pct = round(sch_sb["funding_target_pct"], 2)
            elif sch_sb.get("mkt_val_assets") and sch_sb.get("funding_target_amt"):
                profile.funded_ratio_pct = round(
                    sch_sb["mkt_val_assets"] / sch_sb["funding_target_amt"] * 100.0, 2
                )
            if sch_sb.get("eff_int_rate_pct") is not None:
                profile.discount_rate_pct = round(sch_sb["eff_int_rate_pct"], 2)

        ack = meta.get("ack_id")
        if ack and sch_c_map and ack in sch_c_map:
            providers = sorted(sch_c_map[ack], key=lambda x: -(x.get("total_comp") or 0.0))
            classified: List[Tuple[str, str, Dict[str, Any], Set[str]]] = []
            total_c_fees = 0.0
            for p in providers[:30]:
                codes = set(p.get("service_codes") or [])
                role, canon = _classify_provider(p["name"], p.get("rel", ""), dol_codes=codes)
                if role == "other":
                    continue
                comp = p.get("total_comp") or 0.0
                total_c_fees += comp
                classified.append((role, canon, p, codes))

            non_custody = [c for c in classified if c[0] != "custodian"]
            has_consultant = any(c[0] == "consultant" for c in non_custody)
            is_multi_manager_plan = len(non_custody) >= 5

            for role, canon, p, codes in classified:
                comp = p.get("total_comp") or 0.0
                code_str = f" [DOL codes {','.join(sorted(codes))}]" if codes else ""
                rel_low = (p.get("rel") or "").lower()
                explicit_ocio = any(k in rel_low for k in ("ocio", "outsourced", "discretionary"))
                fee_share = (comp / total_c_fees) if total_c_fees > 0 else 0.0

                effective_role = role
                if role == "ocio" and is_multi_manager_plan and not explicit_ocio:
                    if has_consultant or fee_share < 0.50:
                        effective_role = "manager"

                if effective_role == "ocio" and not profile.current_ocio:
                    profile.current_ocio = canon
                    profile.ocio_source = f"DOL Form 5500 Sch. C ({fy}){code_str}"
                elif effective_role == "consultant" and not profile.investment_consultant:
                    profile.investment_consultant = canon
                    profile.consultant_source = f"DOL Form 5500 Sch. C ({fy}){code_str}"
                elif effective_role == "custodian" and not profile.custodian:
                    profile.custodian = canon
                profile.incumbent_managers.append(
                    {
                        "name": canon,
                        "raw_name": clean_org_name(p["name"]),
                        "role": effective_role,
                        "service_desc": p.get("rel", ""),
                        "service_codes": sorted(codes),
                        "fee_usd": comp if comp > 0 else None,
                        "direct_fee_usd": p.get("direct_comp") or None,
                        "indirect_fee_usd": p.get("indirect_comp") or None,
                        "source": f"DOL Form 5500 Sch. C ({fy})",
                    }
                )
            if total_c_fees > 0 and (profile.total_fees_usd is None or total_c_fees > profile.total_fees_usd):
                profile.total_fees_usd = total_c_fees
                if inst.get("aum_usd"):
                    profile.estimated_fee_bps = round(total_c_fees / inst["aum_usd"] * 10000.0, 1)
            if profile.incumbent_managers:
                profile.citations.append(
                    {
                        "field": "service_providers",
                        "value": f"{len(profile.incumbent_managers)} investment providers from Schedule C + DOL service codes",
                        "source": f"DOL Form 5500 Schedule C ({fy})",
                        "url": "https://www.efast.dol.gov/5500Search/",
                        "confidence": 0.97,
                    }
                )

        if dol_history_map and inst.get("ein") and inst.get("dol_plan_num"):
            plan_key = (str(inst["ein"]).zfill(9), str(inst["dol_plan_num"]).zfill(3))
            for hrow in dol_history_map.get(plan_key, []):
                yr = safe_int(hrow.get("year"))
                if yr:
                    _merge_history_year(profile.historical_filings, yr, hrow)
            hist_rets = [h["return_pct"] for h in profile.historical_filings if h.get("return_pct") is not None]
            if hist_rets and profile.return_1yr_pct is None:
                profile.return_1yr_pct = hist_rets[-1]

        cik = inst.get("cik")
        if cik:
            self._extract_sec_db_facts(cik, profile, parse_10k_footnotes=parse_10k_footnotes)
