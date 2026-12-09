from __future__ import annotations

import csv
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional, Tuple

from services.mandy.base import BaseAgent, CACHE_DIR
from services.mandy.models import InstitutionRecord, MAX_AUM_USD, MIN_AUM_USD
from services.mandy.utils import clean_org_name, safe_float


class InsuranceScoutAgent(BaseAgent):
    """
    Discovers US Insurance Companies with General Account Invested Assets in [$250M, $5B]
    via SEC EDGAR XBRL and IRS EO BMF nonprofit/mutual insurers.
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
                    val = safe_float(item.get("val"))
                    if val is None or val < min_aum or val > max_aum:
                        continue
                    cik = str(item.get("cik", "")).zfill(10)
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

        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = [pool.submit(_check_cik, c) for c in candidates.values()]
            for f in as_completed(futs):
                rec = f.result()
                if rec:
                    records.append(rec)

        return records, processed

    def _discover_nonprofit_mutual_insurers(self, min_aum: float, max_aum: float) -> List[InstitutionRecord]:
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
                    aum = safe_float(row.get("ASSET_AMT"))
                    if aum is None or aum < min_aum or aum > max_aum:
                        continue
                    name_u = (row.get("NAME") or "").upper()
                    if subsec != "15" and not any(k in name_u for k in ins_keywords):
                        continue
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
                    sub_seg = (
                        "mutual_insurer"
                        if (subsec == "15" or "MUTUAL" in name_u or "INDEMNITY" in name_u)
                        else "health_plan_insurer"
                    )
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
                                "revenue_amt": safe_float(row.get("REVENUE_AMT")),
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
