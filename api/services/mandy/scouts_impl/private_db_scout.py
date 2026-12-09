from __future__ import annotations

import csv
import io
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from services.mandy.base import BaseAgent, CACHE_DIR
from services.mandy.models import InstitutionRecord, MAX_AUM_USD, MIN_AUM_USD, normalize_name
from services.mandy.utils import clean_org_name, safe_float, safe_int


class PrivateDBScoutAgent(BaseAgent):
    """
    Discovers US Private (Corporate & Taft-Hartley/Multi-Employer) Defined Benefit pension
    plans in [$250M, $5B] from DOL EFAST2 Form 5500 + Schedule H/SB and SEC EDGAR XBRL.
    """

    agent_name = "PrivateDBScoutAgent"
    stage = "scout"

    DB_CODES = ("1A", "1B", "1C", "1D", "1E", "1F", "1G", "1H", "1I")

    def _download_dol_zip(self, filename_stem: str, year: int = 2025, force_refresh: bool = False) -> Optional[Path]:
        for yr in (year, year - 1):
            fname = f"{filename_stem}_{yr}_Latest.zip"
            cache_path = CACHE_DIR / fname
            url = f"https://askebsa.dol.gov/FOIA%20Files/{yr}/Latest/{fname}"
            res = self.http.download_to_cache(url, cache_path, force_refresh=force_refresh, timeout=180)
            if res:
                return res
        return None

    def _open_zip_csv(self, zip_path: Path):
        zf = zipfile.ZipFile(zip_path, "r")
        csv_names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
        if not csv_names:
            zf.close()
            return None, None
        raw_f = zf.open(csv_names[0], "r")
        text_f = io.TextIOWrapper(raw_f, encoding="utf-8", errors="replace", newline="")
        return zf, csv.DictReader(text_f)

    def _discover_from_dol(
        self,
        min_aum: float,
        max_aum: float,
        year: int = 2025,
        force_refresh: bool = False,
    ) -> Tuple[List[InstitutionRecord], int]:
        f5500_zip = self._download_dol_zip("F_5500", year=year, force_refresh=force_refresh)
        sch_h_zip = self._download_dol_zip("F_SCH_H", year=year, force_refresh=force_refresh)
        if not f5500_zip or not sch_h_zip:
            return [], 0

        sch_h_by_ack: Dict[str, Dict[str, Any]] = {}
        zf_h, rdr_h = self._open_zip_csv(sch_h_zip)
        processed = 0
        if rdr_h:
            try:
                for row in rdr_h:
                    processed += 1
                    ack = row.get("ACK_ID")
                    if not ack:
                        continue
                    tot = safe_float(row.get("TOT_ASSETS_EOY_AMT"))
                    if tot is None or tot < min_aum or tot > max_aum:
                        continue
                    sch_h_by_ack[ack] = {
                        "tot_assets_eoy": tot,
                        "net_assets_eoy": safe_float(row.get("NET_ASSETS_EOY_AMT")),
                        "tot_liab_eoy": safe_float(row.get("TOT_LIABILITIES_EOY_AMT")),
                        "inv_mgmt_fees": safe_float(row.get("ADMIN_SRVC_INVST_MGMT_AMT")),
                        "prof_fees": safe_float(row.get("ADMIN_SRVC_PROF_AMT")),
                        "tot_admin_exp": safe_float(row.get("TOT_ADMIN_EXPENSES_AMT")),
                        "cash": (safe_float(row.get("NON_INT_BEAR_CASH_EOY_AMT")) or 0) + (safe_float(row.get("INT_BEAR_CASH_EOY_AMT")) or 0),
                        "govt_sec": safe_float(row.get("US_GOVT_SEC_EOY_AMT")) or 0,
                        "corp_debt": (safe_float(row.get("CORP_DEBT_PREF_EOY_AMT")) or 0) + (safe_float(row.get("CORP_DEBT_OTHER_EOY_AMT")) or 0),
                        "corp_stock": (safe_float(row.get("PREF_STOCK_EOY_AMT")) or 0) + (safe_float(row.get("COMMON_STOCK_EOY_AMT")) or 0),
                        "partnership_jv": safe_float(row.get("PARTNERSHIP_JOINT_EOY_AMT")) or 0,
                        "real_estate": safe_float(row.get("REAL_ESTATE_EOY_AMT")) or 0,
                        "cct": safe_float(row.get("INT_COMMON_TR_EOY_AMT")) or 0,
                        "psa": safe_float(row.get("INT_POOL_SEP_ACCT_EOY_AMT")) or 0,
                        "master_trust": safe_float(row.get("INT_MASTER_TR_EOY_AMT")) or 0,
                        "reg_inv_co": safe_float(row.get("INT_REG_INVST_CO_EOY_AMT")) or 0,
                        "other_inv": safe_float(row.get("OTHER_INVST_EOY_AMT")) or 0,
                    }
            finally:
                zf_h.close()

        records_by_key: Dict[str, InstitutionRecord] = {}
        zf_5, rdr_5 = self._open_zip_csv(f5500_zip)
        if rdr_5:
            try:
                for row in rdr_5:
                    ack = row.get("ACK_ID")
                    if ack not in sch_h_by_ack:
                        continue
                    bnft_codes = (row.get("TYPE_PENSION_BNFT_CODE") or "").upper()
                    if not any(code in bnft_codes for code in self.DB_CODES):
                        continue

                    ein = (row.get("SPONS_DFE_EIN") or "").strip().zfill(9)
                    plan_num = (row.get("SPONS_DFE_PN") or "001").strip().zfill(3)
                    plan_name = clean_org_name(row.get("PLAN_NAME") or row.get("SPONSOR_DFE_NAME") or "")
                    sponsor_name = clean_org_name(row.get("SPONSOR_DFE_NAME") or "")
                    if not plan_name:
                        continue

                    plan_ent = (row.get("TYPE_PLAN_ENTITY_CD") or "").strip()
                    if plan_ent == "1" or any(
                        k in plan_name.upper()
                        for k in (
                            "MULTIEMPLOYER", "TEAMSTERS", "LOCAL ", "UNION", "CARPENTERS",
                            "IBEW", "OPERATING ENGINEERS", "LABORERS", "PLUMBERS", "IRONWORKERS", "SHEET METAL",
                        )
                    ):
                        sub = "multiemployer_db"
                    else:
                        sub = "corporate_db"

                    plan_year_end = (row.get("FORM_TAX_PRD") or row.get("FORM_PLAN_YEAR_BEGIN_DATE") or "").strip()
                    fy = int(plan_year_end[:4]) if len(plan_year_end) >= 4 and plan_year_end[:4].isdigit() else year
                    sch_h = sch_h_by_ack[ack]

                    key = f"dol:{ein}:{plan_num}"
                    rec = InstitutionRecord(
                        id=key,
                        name=plan_name,
                        segment="private_db",
                        sub_segment=sub,
                        ein=ein,
                        dol_plan_num=plan_num,
                        city=clean_org_name(row.get("SPONS_DFE_MAIL_US_CITY") or "") or None,
                        state=(row.get("SPONS_DFE_MAIL_US_STATE") or "").strip().upper() or None,
                        aum_usd=sch_h["tot_assets_eoy"],
                        aum_as_of_year=fy,
                        source_name="DOL EFAST2 Form 5500",
                        source_url="https://www.efast.dol.gov/5500Search/",
                        raw_meta={
                            "ack_id": ack,
                            "dol_year": year,
                            "sponsor_name": sponsor_name,
                            "type_pension_bnft_code": bnft_codes,
                            "type_plan_entity_cd": plan_ent,
                            "tot_active_partcp_cnt": safe_int(row.get("TOT_ACTIVE_PARTCP_CNT")),
                            "sch_h": sch_h,
                        },
                    )
                    prev = records_by_key.get(key)
                    if prev is None or (rec.aum_usd or 0) > (prev.aum_usd or 0):
                        records_by_key[key] = rec
            finally:
                zf_5.close()

        sb_zip = self._download_dol_zip("F_SCH_SB", year=year, force_refresh=force_refresh)
        if sb_zip and records_by_key:
            ack_to_rec = {r.raw_meta["ack_id"]: r for r in records_by_key.values() if r.raw_meta.get("ack_id")}
            zf_sb, rdr_sb = self._open_zip_csv(sb_zip)
            if rdr_sb:
                try:
                    for row in rdr_sb:
                        ack = row.get("ACK_ID")
                        if ack not in ack_to_rec:
                            continue
                        rec = ack_to_rec[ack]
                        rec.raw_meta["sch_sb"] = {
                            "funding_target_pct": safe_float(row.get("SB_FNDNG_TRGT_ATTNMT_PCT")),
                            "mkt_val_assets": safe_float(row.get("SB_CURR_MKT_VAL_ASSETS_AMT")),
                            "funding_target_amt": safe_float(row.get("SB_TOT_FNDNG_TRGT_AMT")),
                            "eff_int_rate_pct": safe_float(row.get("SB_EFF_INT_RATE_PRCNT")),
                        }
                finally:
                    zf_sb.close()

        return list(records_by_key.values()), processed

    def _discover_from_sec_xbrl(self, min_aum: float, max_aum: float) -> List[InstitutionRecord]:
        records: List[InstitutionRecord] = []
        seen_ciks: Set[str] = set()
        for period, yr in (("CY2025Q4I", 2025), ("CY2024Q4I", 2024)):
            url = f"https://data.sec.gov/api/xbrl/frames/us-gaap/DefinedBenefitPlanFairValueOfPlanAssets/USD/{period}.json"
            resp = self.http.get(url, timeout=25)
            if resp.status_code != 200:
                continue
            for item in resp.json().get("data", []):
                cik = str(item.get("cik", "")).zfill(10)
                if cik in seen_ciks:
                    continue
                val = safe_float(item.get("val"))
                if val is None or val < min_aum or val > max_aum:
                    continue
                seen_ciks.add(cik)
                loc = (item.get("loc") or "").strip()
                if loc and not loc.startswith("US-"):
                    continue
                state = loc.split("-")[-1] if loc.startswith("US-") and len(loc) == 5 else None
                entity_name = clean_org_name(item.get("entityName", ""))
                records.append(
                    InstitutionRecord(
                        id=f"sec_db:{cik}",
                        name=f"{entity_name} Defined Benefit Pension Plan",
                        segment="private_db",
                        sub_segment="corporate_db",
                        cik=cik,
                        state=state,
                        aum_usd=val,
                        aum_as_of_year=yr,
                        source_name="SEC EDGAR XBRL (10-K)",
                        source_url=f"https://www.sec.gov/edgar/browse/?CIK={cik}",
                        raw_meta={
                            "sponsor_name": entity_name,
                            "accn": item.get("accn"),
                            "end_date": item.get("end"),
                        },
                    )
                )
        return records

    def run(
        self,
        min_aum: float = MIN_AUM_USD,
        max_aum: float = MAX_AUM_USD,
        include_dol_bulk: bool = True,
        year: int = 2025,
        force_refresh: bool = False,
    ) -> Dict[str, Any]:
        all_recs: List[InstitutionRecord] = []
        processed = 0

        dol_recs: List[InstitutionRecord] = []
        if include_dol_bulk:
            dol_recs, dol_proc = self._discover_from_dol(min_aum, max_aum, year=year, force_refresh=force_refresh)
            processed += dol_proc
            all_recs.extend(dol_recs)

        sec_recs = self._discover_from_sec_xbrl(min_aum, max_aum)
        processed += len(sec_recs)

        dol_sponsors = {normalize_name(r.raw_meta.get("sponsor_name") or r.name) for r in dol_recs}
        for sr in sec_recs:
            sp_norm = normalize_name(sr.raw_meta.get("sponsor_name") or sr.name)
            if sp_norm and any(sp_norm in ds or ds in sp_norm for ds in dol_sponsors if len(ds) >= 6):
                for dr in dol_recs:
                    dsn = normalize_name(dr.raw_meta.get("sponsor_name") or dr.name)
                    if dsn and (sp_norm in dsn or dsn in sp_norm):
                        dr.cik = dr.cik or sr.cik
                        break
                continue
            all_recs.append(sr)

        rows = [r.to_row() for r in all_recs]
        rows.sort(key=lambda x: -(x.get("aum_usd") or 0.0))
        upserted = self.store.upsert_institutions(rows)
        by_sub: Dict[str, int] = {}
        for r in rows:
            s = r.get("sub_segment") or "unknown"
            by_sub[s] = by_sub.get(s, 0) + 1
        return {
            "processed": processed,
            "dol_plans": len(dol_recs),
            "sec_only_plans": len(rows) - len(dol_recs),
            "upserted": upserted,
            "by_sub_segment": by_sub,
        }
