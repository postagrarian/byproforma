from __future__ import annotations

import csv
import io
import re
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from services.mandy.base import BaseAgent, CACHE_DIR
from services.mandy.models import (
    InstitutionRecord,
    MAX_AUM_USD,
    MIN_AUM_USD,
    normalize_name,
    stable_id,
)

# ── Helpers ──────────────────────────────────────────────────────────────────

_ACRONYMS = {
    "US", "USA", "LLC", "LLP", "LP", "INC", "NA", "YMCA", "YWCA", "MIT",
    "NYU", "UCLA", "USC", "UCSD", "UCSF", "UNC", "UT", "UVA", "VCU", "OSU",
    "MSU", "PSU", "LSU", "ASU", "FSU", "FIU", "UAB", "UIC", "UMC", "UPMC",
    "IU", "BCBS", "HMO", "PPO", "AFL", "CIO", "UAW", "IBEW", "SEIU", "LIUNA",
    "UFCW", "CWA", "IAM", "AFT", "NEA", "II", "III", "IV", "PC", "MD",
}


def clean_org_name(raw: str) -> str:
    """Fix mojibake and turn IRS ALL-CAPS into readable institutional casing."""
    if not raw:
        return ""
    s = raw.strip()
    # Fix common UTF-8-as-latin1 mojibake from PPD/government feeds
    if "â€" in s:
        try:
            s = s.encode("latin-1").decode("utf-8")
        except Exception:
            s = s.replace("â€™", "'").replace("â€œ", '"').replace("â€\x9d", '"')
    if s.isupper():
        words = []
        for w in s.split():
            bare = re.sub(r"[^A-Z0-9]", "", w)
            if bare in _ACRONYMS:
                words.append(w)
            elif w.lower() in {"of", "the", "and", "for", "in", "at", "to", "by", "on"} and words:
                words.append(w.lower())
            else:
                words.append(w.capitalize())
        s = " ".join(words)
    return re.sub(r"\s+", " ", s).strip()


def _safe_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        return float(str(val).replace(",", "").strip())
    except Exception:
        return None


def _safe_int(val: Any) -> Optional[int]:
    f = _safe_float(val)
    return int(f) if f is not None else None


# ── Agent 1: Endowments, Foundations & Hospital Systems Scout ────────────────

class EFScoutAgent(BaseAgent):
    """
    Discovers US 501(c)(3) Endowments, Private/Community Foundations, and Hospital/Health
    Systems with total assets in [$250M, $5B] from the IRS Exempt Organizations Business
    Master File (eo1.csv - eo4.csv).
    """

    agent_name = "EFScoutAgent"
    stage = "scout"

    IRS_EO_URLS = {
        1: "https://www.irs.gov/pub/irs-soi/eo1.csv",  # Northeast
        2: "https://www.irs.gov/pub/irs-soi/eo2.csv",  # Mid-Atlantic / Great Lakes
        3: "https://www.irs.gov/pub/irs-soi/eo3.csv",  # Gulf / Pacific
        4: "https://www.irs.gov/pub/irs-soi/eo4.csv",  # International / Other
    }

    @staticmethod
    def _classify_ef(name: str, ntee: str, foundation_cd: str) -> Optional[str]:
        n = (name or "").upper()
        nt = (ntee or "").upper().strip()

        # Exclude obvious non-target operating entities (e.g., DAF sponsors/churches/credit unions)
        if any(bad in n for bad in ("DONOR ADVISED", "FIDELITY INVESTMENTS CHARITABLE", "SCHWAB CHARITABLE", "VANGUARD CHARITABLE")):
            return None

        # 1. Hospital & Health Systems
        if nt.startswith(("E2", "E3", "E4")) or any(
            k in n for k in ("HOSPITAL", "HEALTH SYSTEM", "HEALTHCARE SYSTEM", "MEDICAL CENTER", "HEALTH NETWORK", "CLINIC FOUNDATION", "CHILDREN'S HEALTH", "HEALTH CARE SYSTEM")
        ):
            if "FOUNDATION" in n and "HOSPITAL" not in n and "HEALTH SYSTEM" not in n and "MEDICAL CENTER" not in n:
                return "healthcare_foundation"
            return "hospital_health_system"

        # 2. University / College Endowments & Higher Ed Foundations
        if nt.startswith(("B4", "B5", "B82")) or any(
            k in n for k in ("UNIVERSITY", "COLLEGE", "INSTITUTE OF TECHNOLOGY", "SCHOOL OF MEDICINE", "ENDOWMENT")
        ):
            return "university_endowment"

        # 3. Community Foundations
        if nt.startswith("T31") or "COMMUNITY FOUNDATION" in n or "COMMUNITY TRUST" in n:
            return "community_foundation"

        # 4. Private Foundations (IRS foundation codes 03=Private Operating, 04=Private Non-Operating, or NTEE T2*)
        if foundation_cd in ("03", "04") or nt.startswith(("T2", "T3", "T7", "T9")) or "FOUNDATION" in n or "CHARITABLE TRUST" in n or "ENDOWMENT" in n:
            return "private_foundation"

        # 5. Major Cultural / Museum / Research Institutions with investment pools
        if nt.startswith(("A5", "A6", "H", "U")):
            return "cultural_research_endowment"

        return None

    def _download_or_read_region(self, region: int, force_refresh: bool = False) -> Path:
        cache_path = CACHE_DIR / f"irs_eo{region}.csv"
        if cache_path.exists() and not force_refresh:
            return cache_path
        url = self.IRS_EO_URLS[region]
        resp = self.http.get(url, stream=True, timeout=120)
        resp.raise_for_status()
        tmp = cache_path.with_suffix(".csv.tmp")
        with tmp.open("wb") as f:
            for chunk in resp.iter_content(chunk_size=1024 * 256):
                if chunk:
                    f.write(chunk)
        tmp.replace(cache_path)
        return cache_path

    def run(
        self,
        regions: Optional[List[int]] = None,
        min_aum: float = MIN_AUM_USD,
        max_aum: float = MAX_AUM_USD,
        force_refresh: bool = False,
        max_records: Optional[int] = None,
    ) -> Dict[str, Any]:
        target_regions = regions or [1, 2, 3]  # Regions 1-3 cover all 50 US states + DC
        records: List[Dict[str, Any]] = []
        processed = 0
        by_sub: Dict[str, int] = {}

        for reg in target_regions:
            csv_path = self._download_or_read_region(reg, force_refresh=force_refresh)
            with csv_path.open("r", encoding="utf-8", errors="replace", newline="") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    processed += 1
                    if row.get("SUBSECTION") != "03":
                        continue
                    if row.get("STATUS") != "01":
                        continue
                    state = (row.get("STATE") or "").strip().upper()
                    if not state or len(state) != 2:
                        continue
                    aum = _safe_float(row.get("ASSET_AMT"))
                    if aum is None or aum < min_aum or aum > max_aum:
                        continue

                    sub = self._classify_ef(
                        row.get("NAME", ""),
                        row.get("NTEE_CD", ""),
                        (row.get("FOUNDATION") or "").strip(),
                    )
                    if not sub:
                        continue

                    ein = (row.get("EIN") or "").strip().zfill(9)
                    tax_period = (row.get("TAX_PERIOD") or "").strip()
                    fy = int(tax_period[:4]) if len(tax_period) >= 4 and tax_period[:4].isdigit() else None
                    clean_name = clean_org_name(row.get("NAME", ""))

                    rec = InstitutionRecord(
                        id=f"ein:{ein}",
                        name=clean_name,
                        segment="endowment_foundation",
                        sub_segment=sub,
                        ein=ein,
                        city=clean_org_name(row.get("CITY", "")) or None,
                        state=state,
                        aum_usd=aum,
                        aum_as_of_year=fy,
                        source_name="IRS EO BMF",
                        source_url=f"https://projects.propublica.org/nonprofits/organizations/{ein}",
                        raw_meta={
                            "ntee_cd": row.get("NTEE_CD"),
                            "foundation_cd": row.get("FOUNDATION"),
                            "income_amt": _safe_float(row.get("INCOME_AMT")),
                            "revenue_amt": _safe_float(row.get("REVENUE_AMT")),
                            "tax_period": tax_period,
                            "acct_pd": row.get("ACCT_PD"),
                        },
                    )
                    records.append(rec.to_row())
                    by_sub[sub] = by_sub.get(sub, 0) + 1

        records.sort(key=lambda r: -(r.get("aum_usd") or 0.0))
        if max_records:
            records = records[:max_records]
        upserted = self.store.upsert_institutions(records)
        return {
            "processed": processed,
            "upserted": upserted,
            "by_sub_segment": by_sub,
        }


# ── Agent 2: Public Defined Benefit Pension Scout ────────────────────────────

class PublicDBScoutAgent(BaseAgent):
    """
    Discovers US State, County, Municipal, Police/Fire & Teacher Defined Benefit pension
    plans in [$250M, $5B] via the Boston College CRR Public Plans Data JSON API.
    Also captures consultant, funded ratio, asset allocation & fee fields in raw_meta.
    """

    agent_name = "PublicDBScoutAgent"
    stage = "scout"

    PPD_VARS = [
        "PlanName",
        "PlanFullName",
        "StateAbbrev",
        "AdministeringGovt",
        "PlanType",
        "fy",
        "MktAssets_net",
        "ActFundedRatio_GASB",
        "InvestmentReturnAssumption_GASB",
        "InvestmentConsultantName",
        "InvestmentReturn_1yr",
        "InvestmentReturn_5yr",
        "InvestmentReturn_10yr",
        "EQTotal_Actl",
        "FITotal_Actl",
        "PETotal_Actl",
        "Hedge_Actl",
        "PrivateDebt_Actl",
        "COMDTotal_Actl",
        "RECore_Actl",
        "REIT_Actl",
        "REMisc_Actl",
        "CashTotal_Actl",
        "AltMiscTotal_Actl",
        "EQTotal_Fee",
        "FITotal_Fee",
        "PETotal_Fee",
        "AltMiscTotal_Fee",
        "CashTotal_Fee",
    ]

    @staticmethod
    def _classify_public_db(name: str, admin_govt: Any) -> str:
        u = (name or "").upper()
        if any(k in u for k in ("POLICE", "FIRE", "SAFETY", "TROOPER", "PATROL")):
            return "police_fire_db"
        if any(k in u for k in ("TEACHER", "SCHOOL", "EDUCAT", "UNIVERSITY")):
            return "teacher_school_db"
        if str(admin_govt) == "0" or any(k in u for k in ("STATE ", "COMMONWEALTH")):
            return "state_db"
        return "municipal_county_db"

    def run(
        self,
        min_aum: float = MIN_AUM_USD,
        max_aum: float = MAX_AUM_USD,
        fy_start: int = 2016,
        fy_end: int = 2025,
    ) -> Dict[str, Any]:
        url = "https://publicplansdata.org/api/"
        params = {
            "q": "QVariables",
            "variables": ",".join(self.PPD_VARS),
            "filterfystart": str(fy_start),
            "filterfyend": str(fy_end),
            "format": "json",
        }
        resp = self.http.get(url, params=params, timeout=60)
        resp.raise_for_status()
        payload = resp.json()
        if not isinstance(payload, list) or len(payload) < 2:
            return {"processed": 0, "upserted": 0}

        rows = payload[1:]
        # Keep the latest FY per plan with non-null MktAssets_net, merge most recent
        # non-null fields, AND capture full 10-year historical series (`ppd_history`)!
        latest_by_plan: Dict[str, Dict[str, Any]] = {}
        aux_by_plan: Dict[str, Dict[str, Any]] = {}
        history_by_plan: Dict[str, Dict[int, Dict[str, Any]]] = {}

        for r in rows:
            plan_key = (r.get("PlanName") or r.get("PlanFullName") or "").strip()
            if not plan_key:
                continue
            fy = _safe_int(r.get("fy")) or 0
            mkt_k = _safe_float(r.get("MktAssets_net"))

            # Build per-year history snapshot for multi-year consultant tenure, switches & performance
            if fy >= fy_start:
                snap = history_by_plan.setdefault(plan_key, {}).setdefault(fy, {"year": fy, "source": f"PPD FY{fy}"})
                if mkt_k is not None:
                    snap["aum_usd"] = round(mkt_k * 1000.0, 2)
                fnd = _safe_float(r.get("ActFundedRatio_GASB"))
                if fnd is not None:
                    snap["funded_ratio_pct"] = round(fnd * 100.0 if fnd <= 3.0 else fnd, 2)
                r1 = _safe_float(r.get("InvestmentReturn_1yr"))
                if r1 is not None:
                    snap["return_pct"] = round(r1 * 100.0 if abs(r1) <= 1.0 else r1, 2)
                disc = _safe_float(r.get("InvestmentReturnAssumption_GASB"))
                if disc is not None:
                    snap["discount_rate_pct"] = round(disc * 100.0 if disc <= 0.5 else disc, 2)
                cons = (r.get("InvestmentConsultantName") or "").strip()
                if cons and not cons.startswith("#") and cons.lower() not in ("none", "n/a", "internal", "self", "other", "unknown", "#ref!", "#n/a"):
                    snap["consultant_raw"] = cons
                fee_parts = [_safe_float(r.get(k)) for k in ("EQTotal_Fee", "FITotal_Fee", "PETotal_Fee", "AltMiscTotal_Fee", "CashTotal_Fee")]
                fee_vals = [x for x in fee_parts if x is not None and x > 0]
                if fee_vals and mkt_k and mkt_k > 0:
                    tot_f = sum(fee_vals) * 1000.0
                    snap["fee_usd"] = round(tot_f, 2)
                    snap["fee_bps"] = round(tot_f / (mkt_k * 1000.0) * 10000.0, 1)

            aux = aux_by_plan.setdefault(plan_key, {})
            for k in (
                "InvestmentConsultantName", "ActFundedRatio_GASB", "InvestmentReturnAssumption_GASB",
                "InvestmentReturn_1yr", "InvestmentReturn_5yr", "InvestmentReturn_10yr",
                "EQTotal_Actl", "FITotal_Actl", "PETotal_Actl", "Hedge_Actl", "PrivateDebt_Actl",
                "COMDTotal_Actl", "RECore_Actl", "REIT_Actl", "REMisc_Actl", "CashTotal_Actl",
                "AltMiscTotal_Actl", "EQTotal_Fee", "FITotal_Fee", "PETotal_Fee", "AltMiscTotal_Fee", "CashTotal_Fee",
            ):
                if r.get(k) not in (None, "", "None"):
                    prev_fy = aux.get(f"_{k}_fy", -1)
                    if fy >= prev_fy:
                        aux[k] = r.get(k)
                        aux[f"_{k}_fy"] = fy

            if mkt_k is None:
                continue
            cur = latest_by_plan.get(plan_key)
            if cur is None or fy > (_safe_int(cur.get("fy")) or 0):
                latest_by_plan[plan_key] = r

        records: List[Dict[str, Any]] = []
        by_sub: Dict[str, int] = {}

        for plan_key, r in latest_by_plan.items():
            mkt_k = _safe_float(r.get("MktAssets_net"))
            if mkt_k is None:
                continue
            aum_usd = mkt_k * 1000.0
            if aum_usd < min_aum or aum_usd > max_aum:
                continue

            full_name = clean_org_name(r.get("PlanFullName") or plan_key)
            state = (r.get("StateAbbrev") or "").strip().upper() or None
            sub = self._classify_public_db(full_name, r.get("AdministeringGovt"))
            ppd_slug = stable_id("ppd", plan_key, state or "")[:12]

            merged_meta = dict(r)
            merged_meta.update({k: v for k, v in aux_by_plan.get(plan_key, {}).items() if not k.startswith("_")})
            merged_meta["ppd_history"] = [
                v for _, v in sorted((history_by_plan.get(plan_key) or {}).items())
                if len(v) > 2
            ]

            rec = InstitutionRecord(
                id=f"ppd:{ppd_slug}",
                name=full_name,
                segment="public_db",
                sub_segment=sub,
                ppd_id=plan_key,
                state=state,
                aum_usd=aum_usd,
                aum_as_of_year=_safe_int(r.get("fy")),
                source_name="Public Plans Data (Boston College CRR)",
                source_url="https://publicplansdata.org/public-plans-database/",
                raw_meta=merged_meta,
            )
            records.append(rec.to_row())
            by_sub[sub] = by_sub.get(sub, 0) + 1

        records.sort(key=lambda x: -(x.get("aum_usd") or 0.0))
        upserted = self.store.upsert_institutions(records)
        return {
            "processed": len(rows),
            "unique_plans_seen": len(latest_by_plan),
            "upserted": upserted,
            "by_sub_segment": by_sub,
        }


# ── Agent 3: Private / Corporate & Multi-Employer DB Pension Scout ───────────

class PrivateDBScoutAgent(BaseAgent):
    """
    Discovers US Private (Corporate & Taft-Hartley/Multi-Employer) Defined Benefit pension
    plans in [$250M, $5B] from:
      1) DOL EFAST2 Form 5500 + Schedule H + Schedule SB public bulk datasets (authoritative,
         covers both private and public corporations + multi-employer plans, unlocks Sch. C).
      2) SEC EDGAR XBRL DefinedBenefitPlanFairValueOfPlanAssets frame (adds CIK & GAAP PBO).
    """

    agent_name = "PrivateDBScoutAgent"
    stage = "scout"

    # DOL Form 5500 pension benefit codes indicating Defined Benefit plans
    DB_CODES = ("1A", "1B", "1C", "1D", "1E", "1F", "1G", "1H", "1I")

    def _download_dol_zip(self, filename_stem: str, year: int = 2025, force_refresh: bool = False) -> Optional[Path]:
        for yr in (year, year - 1):
            fname = f"{filename_stem}_{yr}_Latest.zip"
            cache_path = CACHE_DIR / fname
            if cache_path.exists() and not force_refresh:
                return cache_path
            url = f"https://askebsa.dol.gov/FOIA%20Files/{yr}/Latest/{fname}"
            resp = self.http.get(url, stream=True, timeout=180)
            if resp.status_code == 200:
                tmp = cache_path.with_suffix(".zip.tmp")
                with tmp.open("wb") as f:
                    for chunk in resp.iter_content(chunk_size=1024 * 512):
                        if chunk:
                            f.write(chunk)
                tmp.replace(cache_path)
                return cache_path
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

        # Step A: scan Schedule H for ACK_IDs with EOY total assets in [$250M, $5B]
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
                    tot = _safe_float(row.get("TOT_ASSETS_EOY_AMT"))
                    if tot is None or tot < min_aum or tot > max_aum:
                        continue
                    sch_h_by_ack[ack] = {
                        "tot_assets_eoy": tot,
                        "net_assets_eoy": _safe_float(row.get("NET_ASSETS_EOY_AMT")),
                        "tot_liab_eoy": _safe_float(row.get("TOT_LIABILITIES_EOY_AMT")),
                        "inv_mgmt_fees": _safe_float(row.get("ADMIN_SRVC_INVST_MGMT_AMT")),
                        "prof_fees": _safe_float(row.get("ADMIN_SRVC_PROF_AMT")),
                        "tot_admin_exp": _safe_float(row.get("TOT_ADMIN_EXPENSES_AMT")),
                        # Schedule H balance sheet asset categories
                        "cash": (_safe_float(row.get("NON_INT_BEAR_CASH_EOY_AMT")) or 0) + (_safe_float(row.get("INT_BEAR_CASH_EOY_AMT")) or 0),
                        "govt_sec": _safe_float(row.get("US_GOVT_SEC_EOY_AMT")) or 0,
                        "corp_debt": (_safe_float(row.get("CORP_DEBT_PREF_EOY_AMT")) or 0) + (_safe_float(row.get("CORP_DEBT_OTHER_EOY_AMT")) or 0),
                        "corp_stock": (_safe_float(row.get("PREF_STOCK_EOY_AMT")) or 0) + (_safe_float(row.get("COMMON_STOCK_EOY_AMT")) or 0),
                        "partnership_jv": _safe_float(row.get("PARTNERSHIP_JOINT_EOY_AMT")) or 0,
                        "real_estate": _safe_float(row.get("REAL_ESTATE_EOY_AMT")) or 0,
                        "cct": _safe_float(row.get("INT_COMMON_TR_EOY_AMT")) or 0,
                        "psa": _safe_float(row.get("INT_POOL_SEP_ACCT_EOY_AMT")) or 0,
                        "master_trust": _safe_float(row.get("INT_MASTER_TR_EOY_AMT")) or 0,
                        "reg_inv_co": _safe_float(row.get("INT_REG_INVST_CO_EOY_AMT")) or 0,
                        "other_inv": _safe_float(row.get("OTHER_INVST_EOY_AMT")) or 0,
                    }
            finally:
                zf_h.close()

        # Step B: scan F_5500 for matching ACK_IDs that are Defined Benefit plans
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

                    # Distinguish multi-employer / Taft-Hartley vs single-employer corporate DB
                    plan_ent = (row.get("TYPE_PLAN_ENTITY_CD") or "").strip()
                    if plan_ent == "1" or any(k in plan_name.upper() for k in ("MULTIEMPLOYER", "TEAMSTERS", "LOCAL ", "UNION", "CARPENTERS", "IBEW", "OPERATING ENGINEERS", "LABORERS", "PLUMBERS", "IRONWORKERS", "SHEET METAL")):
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
                        source_url=f"https://www.efast.dol.gov/5500Search/",
                        raw_meta={
                            "ack_id": ack,
                            "dol_year": year,
                            "sponsor_name": sponsor_name,
                            "type_pension_bnft_code": bnft_codes,
                            "type_plan_entity_cd": plan_ent,
                            "tot_active_partcp_cnt": _safe_int(row.get("TOT_ACTIVE_PARTCP_CNT")),
                            "sch_h": sch_h,
                        },
                    )
                    # Keep latest/largest if duplicate EIN+PN in file
                    prev = records_by_key.get(key)
                    if prev is None or (rec.aum_usd or 0) > (prev.aum_usd or 0):
                        records_by_key[key] = rec
            finally:
                zf_5.close()

        # Step C: attach Schedule SB actuarial funding status where available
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
                            "funding_target_pct": _safe_float(row.get("SB_FNDNG_TRGT_ATTNMT_PCT")),
                            "mkt_val_assets": _safe_float(row.get("SB_CURR_MKT_VAL_ASSETS_AMT")),
                            "funding_target_amt": _safe_float(row.get("SB_TOT_FNDNG_TRGT_AMT")),
                            "eff_int_rate_pct": _safe_float(row.get("SB_EFF_INT_RATE_PRCNT")),
                        }
                finally:
                    zf_sb.close()

        return list(records_by_key.values()), processed

    def _discover_from_sec_xbrl(self, min_aum: float, max_aum: float) -> List[InstitutionRecord]:
        """Supplement with SEC EDGAR XBRL DB pension plan assets (public corporate sponsors)."""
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
                val = _safe_float(item.get("val"))
                if val is None or val < min_aum or val > max_aum:
                    continue
                seen_ciks.add(cik)
                loc = (item.get("loc") or "").strip()
                state = loc.split("-")[-1] if loc.startswith("US-") and len(loc) == 5 else None
                if loc and not loc.startswith("US-"):
                    continue  # US-only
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

        # Deduplicate SEC corporate sponsors against DOL sponsors by normalized sponsor name
        dol_sponsors = {normalize_name(r.raw_meta.get("sponsor_name") or r.name) for r in dol_recs}
        for sr in sec_recs:
            sp_norm = normalize_name(sr.raw_meta.get("sponsor_name") or sr.name)
            if sp_norm and any(sp_norm in ds or ds in sp_norm for ds in dol_sponsors if len(ds) >= 6):
                # Attach CIK to matching DOL record(s) instead of duplicating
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


# ── Agent 4: Insurance General Account Scout ─────────────────────────────────

class InsuranceScoutAgent(BaseAgent):
    """
    Discovers US Insurance Companies with General Account Invested Assets in [$250M, $5B]:
      1) Public US Insurers via SEC EDGAR XBRL (`Investments` + `AvailableForSaleSecuritiesDebtSecurities`)
         filtered to Insurance SIC codes (6311, 6321, 6324, 6331, 6351, 6361, 6399).
      2) Nonprofit Health Insurers / BlueCross Regional Plans & Mutual Insurance Associations
         from IRS EO BMF (subsections 03/04/15, NTEE E80/E86/insurance keywords) — high-propensity
         OCIO mandates that also file Form 990 with full investment contractor & fee disclosures.
    """

    agent_name = "InsuranceScoutAgent"
    stage = "scout"

    INSURANCE_SICS = {
        "6311": "life_insurer",
        "6321": "accident_health_insurer",
        "6324": "health_insurer",
        "6331": "pc_insurer",
        "6351": "surety_specialty_insurer",
        "6361": "title_insurer",
        "6399": "specialty_insurer",
    }

    def _discover_sec_insurers(self, min_aum: float, max_aum: float) -> Tuple[List[InstitutionRecord], int]:
        # Gather candidate CIKs with reported investments in range from SEC XBRL frames
        candidates: Dict[str, Dict[str, Any]] = {}
        processed = 0
        for tag in ("Investments", "AvailableForSaleSecuritiesDebtSecurities"):
            for period, yr in (("CY2025Q4I", 2025), ("CY2024Q4I", 2024)):
                url = f"https://data.sec.gov/api/xbrl/frames/us-gaap/{tag}/USD/{period}.json"
                resp = self.http.get(url, timeout=25)
                if resp.status_code != 200:
                    continue
                for item in resp.json().get("data", []):
                    processed += 1
                    loc = (item.get("loc") or "").strip()
                    if loc and not loc.startswith("US-"):
                        continue
                    val = _safe_float(item.get("val"))
                    if val is None or val < min_aum or val > max_aum:
                        continue
                    cik = str(item.get("cik", "")).zfill(10)
                    # Prefer 'Investments' (total general account) and newer year
                    prev = candidates.get(cik)
                    if prev is None or (tag == "Investments" and prev["tag"] != "Investments") or (
                        tag == prev["tag"] and yr > prev["year"]
                    ):
                        candidates[cik] = {
                            "cik": cik,
                            "name": item.get("entityName", ""),
                            "val": val,
                            "year": yr,
                            "loc": loc,
                            "tag": tag,
                            "accn": item.get("accn"),
                        }

        # Filter candidates by checking SEC submissions metadata for Insurance SIC codes (6311-6399)
        records: List[InstitutionRecord] = []

        def _check_cik(cand: Dict[str, Any]) -> Optional[InstitutionRecord]:
            cik = cand["cik"]
            sub_url = f"https://data.sec.gov/submissions/CIK{cik}.json"
            try:
                r = self.http.get(sub_url, timeout=20)
                if r.status_code != 200:
                    return None
                meta = r.json()
            except Exception:
                return None
            sic = str(meta.get("sic") or "").strip()
            if sic not in self.INSURANCE_SICS:
                return None

            biz_addr = (meta.get("addresses") or {}).get("business") or {}
            state = (biz_addr.get("stateOrCountry") or "").strip().upper()
            if not state and cand["loc"].startswith("US-"):
                state = cand["loc"].split("-")[-1]
            # US states are 2 letters; reject foreign country codes like E9/BM/KY/GB
            if len(state) != 2 or state in {"BM", "KY", "IE", "CH", "GB", "CA", "JP", "CN", "DE", "FR", "NL"}:
                return None

            tickers = meta.get("tickers") or []
            website = meta.get("website") or None
            if website and not website.startswith("http"):
                website = f"https://{website}"

            return InstitutionRecord(
                id=f"cik:{cik}",
                name=clean_org_name(meta.get("name") or cand["name"]),
                segment="insurance",
                sub_segment=self.INSURANCE_SICS[sic],
                cik=cik,
                ein=(str(meta.get("ein") or "").zfill(9) if meta.get("ein") else None),
                city=clean_org_name(biz_addr.get("city") or "") or None,
                state=state,
                website=website,
                aum_usd=cand["val"],
                aum_as_of_year=cand["year"],
                source_name="SEC EDGAR (10-K XBRL)",
                source_url=f"https://www.sec.gov/edgar/browse/?CIK={cik}",
                raw_meta={
                    "sic": sic,
                    "sic_description": meta.get("sicDescription"),
                    "tickers": tickers,
                    "xbrl_tag": cand["tag"],
                    "accn": cand["accn"],
                },
            )

        # Polite concurrency (max 4 workers, rate-limited by PoliteHttpClient)
        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = [pool.submit(_check_cik, c) for c in candidates.values()]
            for f in as_completed(futs):
                rec = f.result()
                if rec:
                    records.append(rec)

        return records, processed

    def _discover_nonprofit_mutual_insurers(self, min_aum: float, max_aum: float) -> List[InstitutionRecord]:
        """
        Scan cached IRS EO BMF files for 501(c)(15) mutual insurers and 501(c)(4)/501(c)(3)
        nonprofit health insurers / BlueCross BlueShield regional plans ($250M-$5B).
        """
        records: List[InstitutionRecord] = []
        ins_keywords = (
            "BLUE CROSS", "BLUECROSS", "BLUE SHIELD", "BLUESHIELD", "HEALTH PLAN",
            "MUTUAL INSURANCE", "INSURANCE COMPANY", "INSURANCE ASSOCIATION",
            "INSURANCE EXCHANGE", "INDEMNITY", "ASSURANCE", "UNDERWRITERS",
            "DELTA DENTAL", "KAISER FOUNDATION HEALTH", "PRIORITY HEALTH",
            "INDEPENDENCE HEALTH", "CAREMARK", "CAREFIRST", "HIGHMARK", "REGENCE",
            "HORIZON HEALTHCARE", "PREMERA", "EMBLEMHEALTH", "EXCELLUS", "TUFTS HEALTH",
            "TUFTS ASSOCIATED HEALTH", "POINT32HEALTH", "HARVARD PILGRIM", "HEALTHPARTNERS", "MVP HEALTH",
            "SECURITY HEALTH PLAN", "QUARTZ HEALTH", "GEISINGER HEALTH PLAN",
        )
        for reg in (1, 2, 3):
            csv_path = CACHE_DIR / f"irs_eo{reg}.csv"
            if not csv_path.exists():
                continue
            with csv_path.open("r", encoding="utf-8", errors="replace", newline="") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    if row.get("STATUS") != "01":
                        continue
                    subsec = (row.get("SUBSECTION") or "").strip()
                    if subsec not in ("03", "04", "08", "09", "12", "15"):
                        continue
                    aum = _safe_float(row.get("ASSET_AMT"))
                    if aum is None or aum < min_aum or aum > max_aum:
                        continue
                    name_u = (row.get("NAME") or "").upper()
                    if subsec != "15" and not any(k in name_u for k in ins_keywords):
                        continue
                    # Skip universities, colleges, and pure hospitals picked up by EFScout
                    if any(excl in name_u for excl in ("COLLEGE", "UNIVERSITY", "SCHOOL OF")) and "HEALTH PLAN" not in name_u:
                        continue
                    if "HOSPITAL" in name_u and "HEALTH PLAN" not in name_u and "INSURANCE" not in name_u:
                        continue
                    state = (row.get("STATE") or "").strip().upper()
                    if len(state) != 2:
                        continue
                    ein = (row.get("EIN") or "").strip().zfill(9)
                    tax_period = (row.get("TAX_PERIOD") or "").strip()
                    fy = int(tax_period[:4]) if len(tax_period) >= 4 and tax_period[:4].isdigit() else None
                    sub_seg = "mutual_insurer" if (subsec == "15" or "MUTUAL" in name_u or "INDEMNITY" in name_u) else "health_plan_insurer"
                    records.append(
                        InstitutionRecord(
                            id=f"ins_ein:{ein}",
                            name=clean_org_name(row.get("NAME", "")),
                            segment="insurance",
                            sub_segment=sub_seg,
                            ein=ein,
                            city=clean_org_name(row.get("CITY", "")) or None,
                            state=state,
                            aum_usd=aum,
                            aum_as_of_year=fy,
                            source_name="IRS EO BMF (Nonprofit/Mutual Insurer)",
                            source_url=f"https://projects.propublica.org/nonprofits/organizations/{ein}",
                            raw_meta={
                                "subsection": subsec,
                                "ntee_cd": row.get("NTEE_CD"),
                                "revenue_amt": _safe_float(row.get("REVENUE_AMT")),
                            },
                        )
                    )
        return records

    def run(
        self,
        min_aum: float = MIN_AUM_USD,
        max_aum: float = MAX_AUM_USD,
        include_nonprofit_mutual: bool = True,
    ) -> Dict[str, Any]:
        sec_recs, processed = self._discover_sec_insurers(min_aum, max_aum)
        np_recs = self._discover_nonprofit_mutual_insurers(min_aum, max_aum) if include_nonprofit_mutual else []

        all_recs = sec_recs + np_recs
        rows = [r.to_row() for r in all_recs]
        rows.sort(key=lambda x: -(x.get("aum_usd") or 0.0))
        upserted = self.store.upsert_institutions(rows)
        by_sub: Dict[str, int] = {}
        for r in rows:
            s = r.get("sub_segment") or "unknown"
            by_sub[s] = by_sub.get(s, 0) + 1
        return {
            "processed": processed + len(np_recs),
            "sec_insurers": len(sec_recs),
            "nonprofit_mutual_insurers": len(np_recs),
            "upserted": upserted,
            "by_sub_segment": by_sub,
        }
