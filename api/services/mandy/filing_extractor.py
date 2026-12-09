from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional, Tuple

from services.mandy.base import BaseAgent
from services.mandy.extractors import (
    DOL5500ExtractorMixin,
    IRS990ExtractorMixin,
    PPDExtractorMixin,
    SECEdgarExtractorMixin,
    _classify_provider,
    _is_investment_vendor,
    extract_allocation_from_prose,
)
from services.mandy.models import ContactRecord, IntelProfileRecord


class FilingExtractorAgent(
    IRS990ExtractorMixin,
    PPDExtractorMixin,
    DOL5500ExtractorMixin,
    SECEdgarExtractorMixin,
    BaseAgent,
):
    """
    Stage 2 Agent #5 — Deep Multi-Year Deterministic Public Filing Parser.

    Coordinates IRS 990/990-PF, Boston College PPD, DOL Form 5500, and SEC EDGAR 10-K
    extractors with bounded worker concurrency and batch persistence.
    """

    agent_name = "FilingExtractorAgent"
    stage = "filing"

    def __init__(self, store, http=None):
        super().__init__(store, http=http)
        self._irs_xml_index_multi: Optional[Dict[str, List[Tuple[int, str, str]]]] = None
        self._dol_sch_c_cache: Dict[int, Dict[str, List[Dict[str, Any]]]] = {}
        self._ppd_bulk_cache: Optional[Dict[str, List[Dict[str, Any]]]] = None
        self._index_lock = threading.Lock()
        self._ppd_lock = threading.Lock()

    def _extract_single(
        self,
        inst: Dict[str, Any],
        existing: Dict[str, Any],
        *,
        sch_c_map: Dict[str, List[Dict[str, Any]]],
        dol_history_map: Dict[Tuple[str, str], List[Dict[str, Any]]],
        download_990_xml: bool,
        parse_10k_footnotes: bool,
        xml_hist_years: int,
    ) -> Tuple[Dict[str, Any], Dict[str, Any], List[Dict[str, Any]]]:
        inst_copy = dict(inst)
        profile = IntelProfileRecord(
            institution_id=inst_copy["id"],
            current_ocio=existing.get("current_ocio"),
            ocio_tenure_years=existing.get("ocio_tenure_years"),
            ocio_source=existing.get("ocio_source"),
            investment_consultant=existing.get("investment_consultant"),
            consultant_tenure_years=existing.get("consultant_tenure_years"),
            consultant_source=existing.get("consultant_source"),
            custodian=existing.get("custodian"),
            incumbent_managers=list(existing.get("incumbent_managers") or []),
            asset_allocation=dict(existing.get("asset_allocation") or {}),
            allocation_as_of=existing.get("allocation_as_of"),
            total_fees_usd=existing.get("total_fees_usd"),
            estimated_fee_bps=existing.get("estimated_fee_bps"),
            funded_ratio_pct=existing.get("funded_ratio_pct"),
            discount_rate_pct=existing.get("discount_rate_pct"),
            eroa_pct=existing.get("eroa_pct"),
            return_1yr_pct=existing.get("return_1yr_pct"),
            return_5yr_pct=existing.get("return_5yr_pct"),
            return_10yr_pct=existing.get("return_10yr_pct"),
            spending_rate_pct=existing.get("spending_rate_pct"),
            net_inv_yield_pct=existing.get("net_inv_yield_pct"),
            active_rfp=bool(existing.get("active_rfp")),
            dossier_summary=existing.get("dossier_summary"),
            citations=list(existing.get("citations") or []),
            historical_filings=list(existing.get("historical_filings") or []),
            insights=list(existing.get("insights") or []),
            peer_benchmarks=dict(existing.get("peer_benchmarks") or {}),
        )
        contacts: List[ContactRecord] = []

        seg = inst_copy.get("segment")
        if seg == "endowment_foundation":
            self._extract_ef_institution(
                inst_copy,
                profile,
                contacts,
                download_990_xml=download_990_xml,
                history_years=xml_hist_years,
            )
        elif seg == "public_db":
            self._extract_public_db(inst_copy, profile)
        elif seg == "private_db":
            self._extract_private_db(
                inst_copy,
                profile,
                sch_c_map=sch_c_map,
                dol_history_map=dol_history_map,
                parse_10k_footnotes=parse_10k_footnotes,
            )
        elif seg == "insurance":
            self._extract_insurance(
                inst_copy,
                profile,
                contacts,
                download_990_xml=download_990_xml,
                parse_10k_footnotes=parse_10k_footnotes,
                history_years=xml_hist_years,
            )

        seen_m = set()
        dedup_m = []
        for m in profile.incumbent_managers:
            k = (m.get("name"), m.get("role"))
            if k not in seen_m:
                seen_m.add(k)
                dedup_m.append(m)
        profile.incumbent_managers = dedup_m
        inst_copy["enrichment_status"] = "filing_extracted"

        return inst_copy, profile.to_row(), [c.to_row() for c in contacts]

    def run(
        self,
        institution_ids: Optional[List[str]] = None,
        segment: Optional[str] = None,
        limit: int = 25,
        download_990_xml: bool = True,
        load_dol_sch_c: bool = True,
        parse_10k_footnotes: bool = True,
        deep_history: bool = True,
        max_workers: int = 6,
    ) -> Dict[str, Any]:
        if institution_ids:
            insts = self.store.get_institutions_by_ids(institution_ids)
        else:
            insts, _ = self.store.list_institutions(segment=segment, sort_by="aum_desc", limit=limit)

        if not insts:
            return {"processed": 0, "upserted": 0, "contacts_upserted": 0, "errors": []}

        # Pre-warm shared bulk lookups once before parallel extraction
        sch_c_map: Dict[str, List[Dict[str, Any]]] = {}
        dol_history_map: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        if load_dol_sch_c:
            target_acks = {
                (i.get("raw_meta") or {}).get("ack_id")
                for i in insts
                if i.get("segment") == "private_db" and (i.get("raw_meta") or {}).get("ack_id")
            }
            if target_acks:
                sch_c_map = self._load_dol_sch_c(year=2025, target_acks=target_acks)
            if deep_history:
                ein_pn_keys = {
                    (str(i["ein"]).zfill(9), str(i["dol_plan_num"]).zfill(3))
                    for i in insts
                    if i.get("segment") == "private_db" and i.get("ein") and i.get("dol_plan_num")
                }
                if ein_pn_keys:
                    dol_history_map = self._load_dol_multi_year_history(
                        ein_pn_keys, years=(2025, 2024, 2023, 2022)
                    )

        if download_990_xml and any(
            i.get("ein") and i.get("segment") in ("endowment_foundation", "insurance")
            for i in insts
        ):
            self._load_irs_xml_index_multi()

        existing_profiles = self.store.get_profiles_map([i["id"] for i in insts])
        xml_hist_years = 3 if deep_history else 1

        updated_insts: List[Dict[str, Any]] = []
        updated_profiles: List[Dict[str, Any]] = []
        all_contacts: List[Dict[str, Any]] = []
        errors: List[Dict[str, str]] = []

        worker_count = max(1, min(max_workers, len(insts)))
        with ThreadPoolExecutor(max_workers=worker_count) as pool:
            futs = {
                pool.submit(
                    self._extract_single,
                    inst,
                    existing_profiles.get(inst["id"], {}),
                    sch_c_map=sch_c_map,
                    dol_history_map=dol_history_map,
                    download_990_xml=download_990_xml,
                    parse_10k_footnotes=parse_10k_footnotes,
                    xml_hist_years=xml_hist_years,
                ): inst
                for inst in insts
            }
            for fut in as_completed(futs):
                inst = futs[fut]
                try:
                    inst_row, prof_row, contact_rows = fut.result()
                    updated_insts.append(inst_row)
                    updated_profiles.append(prof_row)
                    all_contacts.extend(contact_rows)
                except Exception as exc:
                    errors.append(
                        {
                            "institution_id": inst["id"],
                            "name": inst.get("name", ""),
                            "error": str(exc)[:240],
                        }
                    )

        profiles_written = self.store.upsert_profiles(updated_profiles) if updated_profiles else 0
        contacts_written = self.store.upsert_contacts(all_contacts) if all_contacts else 0
        if updated_insts:
            self.store.upsert_institutions(updated_insts)

        return {
            "processed": len(insts),
            "upserted": profiles_written,
            "contacts_upserted": contacts_written,
            "error_count": len(errors),
            "errors": errors[:20],
        }


__all__ = [
    "FilingExtractorAgent",
    "_classify_provider",
    "_is_investment_vendor",
    "extract_allocation_from_prose",
]
