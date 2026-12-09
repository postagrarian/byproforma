from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Dict, List, Optional

from services.mandy.base import PoliteHttpClient
from services.mandy.filing_extractor import FilingExtractorAgent
from services.mandy.models import MAX_AUM_USD, MIN_AUM_USD, SEGMENTS
from services.mandy.scouts import (
    EFScoutAgent,
    InsuranceScoutAgent,
    PrivateDBScoutAgent,
    PublicDBScoutAgent,
)
from services.mandy.store import MandyStore
from services.mandy.synthesis import SynthesisScoringAgent
from services.mandy.web_intel import WebIntelAgent


class MandyOrchestrator:
    """
    Component #8 — Multi-Agent Pipeline Coordinator for Mandy.

    Coordinates:
      - Stage 1 (Universe Scouts): EFScoutAgent, PublicDBScoutAgent, PrivateDBScoutAgent, InsuranceScoutAgent
      - Stage 2 (Deep Intel): FilingExtractorAgent -> WebIntelAgent -> SynthesisScoringAgent
      - Market Sweep: Global P&I / Chief Investment Officer / FIN News / Institutional Investor / FundFire RSS scan
    """

    def __init__(self, store: Optional[MandyStore] = None):
        self.store = store or MandyStore()
        self.http = PoliteHttpClient()

    def run_scouts(
        self,
        segments: Optional[List[str]] = None,
        min_aum: float = MIN_AUM_USD,
        max_aum: float = MAX_AUM_USD,
        include_dol_bulk: bool = True,
        force_refresh: bool = False,
    ) -> Dict[str, Any]:
        target = segments or list(SEGMENTS)
        results: Dict[str, Any] = {}

        ordered = []
        if "endowment_foundation" in target:
            ordered.append("endowment_foundation")
        for s in target:
            if s != "endowment_foundation":
                ordered.append(s)

        def _run_one(seg: str) -> Dict[str, Any]:
            if seg == "endowment_foundation":
                return EFScoutAgent(self.store, http=self.http).execute(
                    min_aum=min_aum, max_aum=max_aum, force_refresh=force_refresh
                )
            if seg == "public_db":
                return PublicDBScoutAgent(self.store, http=self.http).execute(
                    min_aum=min_aum, max_aum=max_aum
                )
            if seg == "private_db":
                return PrivateDBScoutAgent(self.store, http=self.http).execute(
                    min_aum=min_aum,
                    max_aum=max_aum,
                    include_dol_bulk=include_dol_bulk,
                    force_refresh=force_refresh,
                )
            if seg == "insurance":
                return InsuranceScoutAgent(self.store, http=self.http).execute(
                    min_aum=min_aum, max_aum=max_aum
                )
            raise ValueError(f"Unknown segment: {seg}")

        if "endowment_foundation" in ordered:
            results["endowment_foundation"] = _run_one("endowment_foundation")
            remaining = [s for s in ordered if s != "endowment_foundation"]
        else:
            remaining = ordered

        if remaining:
            with ThreadPoolExecutor(max_workers=len(remaining)) as pool:
                futs = {pool.submit(_run_one, seg): seg for seg in remaining}
                for f in as_completed(futs):
                    seg = futs[f]
                    try:
                        results[seg] = f.result()
                    except Exception as exc:
                        results[seg] = {"error": str(exc)}

        return results

    def run_enrichment(
        self,
        institution_ids: Optional[List[str]] = None,
        segments: Optional[List[str]] = None,
        per_segment_limit: int = 15,
        download_990_xml: bool = True,
        load_dol_sch_c: bool = True,
        run_web_intel: bool = True,
        scrape_websites: bool = True,
        parse_10k_footnotes: bool = True,
        deep_history: bool = True,
        max_workers: int = 6,
    ) -> Dict[str, Any]:
        """Run Stage 2 sequentially per batch: FilingExtractor -> WebIntel -> SynthesisScoring."""
        if institution_ids:
            target_ids = list(dict.fromkeys(institution_ids))
        else:
            target_segs = segments or list(SEGMENTS)
            target_ids = []
            for seg in target_segs:
                rows, _ = self.store.list_institutions(
                    segment=seg, sort_by="aum_desc", limit=per_segment_limit
                )
                target_ids.extend([r["id"] for r in rows])

        if not target_ids:
            return {"status": "empty", "message": "No institutions matched for enrichment"}

        filing_res = FilingExtractorAgent(self.store, http=self.http).execute(
            institution_ids=target_ids,
            download_990_xml=download_990_xml,
            load_dol_sch_c=load_dol_sch_c,
            parse_10k_footnotes=parse_10k_footnotes,
            deep_history=deep_history,
            max_workers=max_workers,
        )

        web_res: Dict[str, Any] = {"skipped": True}
        if run_web_intel:
            web_res = WebIntelAgent(self.store, http=self.http).execute(
                mode="institutions",
                institution_ids=target_ids,
                scrape_websites=scrape_websites,
                max_workers=min(5, max_workers),
            )

        synth_res = SynthesisScoringAgent(self.store, http=self.http).execute(
            institution_ids=target_ids,
        )

        return {
            "target_count": len(target_ids),
            "filing_extractor": filing_res,
            "web_intel": web_res,
            "synthesis": synth_res,
        }

    def run_market_sweep(self, max_per_query: int = 25) -> Dict[str, Any]:
        """Scan P&I, ai-cio, Institutional Investor, FIN News & FundFire headlines for fresh OCIO/RFP activity."""
        return WebIntelAgent(self.store, http=self.http).execute(
            mode="market_sweep",
        )

    def run_deep_dive(
        self,
        institution_id: str,
        *,
        website_url: Optional[str] = None,
        custom_query: Optional[str] = None,
        include_related: bool = True,
        download_990_xml: bool = True,
        load_dol_sch_c: bool = True,
        run_web_intel: bool = True,
        scrape_websites: bool = True,
        parse_10k_footnotes: bool = True,
    ) -> Dict[str, Any]:
        """
        Targeted Deep Dive on a single institution (and optionally its bundled sibling entities):
        updates website if supplied, pulls full multi-year filings, performs site-specific + custom
        web/PDF searches, and refreshes scoring, insights, and fidelity.
        """
        inst = self.store.get_institution(institution_id)
        if not inst:
            raise ValueError(f"Institution not found: {institution_id}")

        if website_url and website_url.strip():
            w = website_url.strip()
            if not w.startswith(("http://", "https://")):
                w = f"https://{w}"
            inst["website"] = w
            self.store.upsert_institutions([inst])

        target_ids = [institution_id]
        bundled_siblings: List[str] = []
        if include_related:
            rel = self.store.get_related_entities(institution_id)
            for sib in rel.get("related_entities") or []:
                target_ids.append(sib["id"])
                bundled_siblings.append(sib["id"])

        filing_res = FilingExtractorAgent(self.store, http=self.http).execute(
            institution_ids=target_ids,
            download_990_xml=download_990_xml,
            load_dol_sch_c=load_dol_sch_c,
            parse_10k_footnotes=parse_10k_footnotes,
            deep_history=True,
            max_workers=min(4, len(target_ids)),
        )

        web_res: Dict[str, Any] = {"skipped": True}
        if run_web_intel:
            web_res = WebIntelAgent(self.store, http=self.http).execute(
                mode="institutions",
                institution_ids=target_ids,
                scrape_websites=scrape_websites,
                use_serper=True,
                parse_pdfs=True,
                max_news_per_inst=15,
                max_workers=min(4, len(target_ids)),
                deep_dive=True,
                custom_query=custom_query,
            )

        synth_res = SynthesisScoringAgent(self.store, http=self.http).execute(
            institution_ids=target_ids,
        )
        dossier = self.store.get_dossier(institution_id) or {}
        return {
            "institution_id": institution_id,
            "target_ids": target_ids,
            "bundled_siblings_included": bundled_siblings,
            "filing_extractor": filing_res,
            "web_intel": web_res,
            "synthesis": synth_res,
            "fidelity": dossier.get("fidelity"),
        }
