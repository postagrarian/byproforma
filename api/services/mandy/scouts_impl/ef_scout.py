from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Dict, List, Optional

from services.mandy.base import BaseAgent, CACHE_DIR
from services.mandy.models import InstitutionRecord, MAX_AUM_USD, MIN_AUM_USD
from services.mandy.utils import clean_org_name, safe_float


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

        if any(
            bad in n
            for bad in (
                "DONOR ADVISED",
                "FIDELITY INVESTMENTS CHARITABLE",
                "SCHWAB CHARITABLE",
                "VANGUARD CHARITABLE",
            )
        ):
            return None

        if nt.startswith(("E2", "E3", "E4")) or any(
            k in n
            for k in (
                "HOSPITAL",
                "HEALTH SYSTEM",
                "HEALTHCARE SYSTEM",
                "MEDICAL CENTER",
                "HEALTH NETWORK",
                "CLINIC FOUNDATION",
                "CHILDREN'S HEALTH",
                "HEALTH CARE SYSTEM",
            )
        ):
            if "FOUNDATION" in n and "HOSPITAL" not in n and "HEALTH SYSTEM" not in n and "MEDICAL CENTER" not in n:
                return "healthcare_foundation"
            return "hospital_health_system"

        if nt.startswith(("B4", "B5", "B82")) or any(
            k in n for k in ("UNIVERSITY", "COLLEGE", "INSTITUTE OF TECHNOLOGY", "SCHOOL OF MEDICINE", "ENDOWMENT")
        ):
            return "university_endowment"

        if nt.startswith("T31") or "COMMUNITY FOUNDATION" in n or "COMMUNITY TRUST" in n:
            return "community_foundation"

        if (
            foundation_cd in ("03", "04")
            or nt.startswith(("T2", "T3", "T7", "T9"))
            or "FOUNDATION" in n
            or "CHARITABLE TRUST" in n
            or "ENDOWMENT" in n
        ):
            return "private_foundation"

        if nt.startswith(("A5", "A6", "H", "U")):
            return "cultural_research_endowment"

        return None

    def _download_or_read_region(self, region: int, force_refresh: bool = False) -> Path:
        cache_path = CACHE_DIR / f"irs_eo{region}.csv"
        downloaded = self.http.download_to_cache(
            self.IRS_EO_URLS[region],
            cache_path,
            force_refresh=force_refresh,
            timeout=120,
            chunk_size=1024 * 256,
        )
        if not downloaded:
            raise RuntimeError(f"Failed to download IRS EO region {region}")
        return downloaded

    def run(
        self,
        regions: Optional[List[int]] = None,
        min_aum: float = MIN_AUM_USD,
        max_aum: float = MAX_AUM_USD,
        force_refresh: bool = False,
        max_records: Optional[int] = None,
    ) -> Dict[str, Any]:
        target_regions = regions or [1, 2, 3]
        records: List[Dict[str, Any]] = []
        processed = 0
        by_sub: Dict[str, int] = {}

        for reg in target_regions:
            csv_path = self._download_or_read_region(reg, force_refresh=force_refresh)
            with csv_path.open("r", encoding="utf-8", errors="replace", newline="") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    processed += 1
                    if row.get("SUBSECTION") != "03" or row.get("STATUS") != "01":
                        continue
                    state = (row.get("STATE") or "").strip().upper()
                    if not state or len(state) != 2:
                        continue
                    aum = safe_float(row.get("ASSET_AMT"))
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

                    rec = InstitutionRecord(
                        id=f"ein:{ein}",
                        name=clean_org_name(row.get("NAME", "")),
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
                            "income_amt": safe_float(row.get("INCOME_AMT")),
                            "revenue_amt": safe_float(row.get("REVENUE_AMT")),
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
