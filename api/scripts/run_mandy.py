#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Ensure api/ is on sys.path when invoked from repo root
API_DIR = Path(__file__).resolve().parents[1]
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

from services.mandy.orchestrator import MandyOrchestrator
from services.mandy.store import MandyStore


def main() -> None:
    parser = argparse.ArgumentParser(description="Mandy — Multi-Agent OCIO Competitive Intelligence CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_scout = sub.add_parser("scouts", help="Run Stage 1 Universe Scouts ($250M-$5B US)")
    p_scout.add_argument("--segments", nargs="*", help="Subset of segments: endowment_foundation public_db private_db insurance")
    p_scout.add_argument("--no-dol-bulk", action="store_true", help="Skip DOL 5500 bulk zip download (use SEC XBRL only for Private DB)")
    p_scout.add_argument("--refresh", action="store_true", help="Force re-download cached bulk files")

    p_enrich = sub.add_parser("enrich", help="Run Stage 2 Deep Intel (Filing -> WebIntel -> Synthesis)")
    p_enrich.add_argument("--segments", nargs="*", help="Subset of segments to enrich")
    p_enrich.add_argument("--ids", nargs="*", help="Specific institution IDs to enrich")
    p_enrich.add_argument("--limit", type=int, default=10, help="Top-N institutions per segment (default: 10)")
    p_enrich.add_argument("--no-990-xml", action="store_true", help="Skip downloading large IRS 990 XML batch zips")
    p_enrich.add_argument("--no-sch-c", action="store_true", help="Skip downloading DOL Form 5500 Schedule C")
    p_enrich.add_argument("--no-web", action="store_true", help="Skip WebIntelAgent RSS/site scraping")

    sub.add_parser("sweep", help="Run global trade-press headline sweep (P&I, ai-cio, FIN News, II, FundFire)")
    sub.add_parser("summary", help="Print database summary & sample top enriched dossiers")

    args = parser.parse_args()
    store = MandyStore()
    orch = MandyOrchestrator(store=store)

    if args.cmd == "scouts":
        res = orch.run_scouts(
            segments=args.segments,
            include_dol_bulk=not args.no_dol_bulk,
            force_refresh=args.refresh,
        )
        print(json.dumps(res, indent=2, default=str))
    elif args.cmd == "enrich":
        res = orch.run_enrichment(
            institution_ids=args.ids,
            segments=args.segments,
            per_segment_limit=args.limit,
            download_990_xml=not args.no_990_xml,
            load_dol_sch_c=not args.no_sch_c,
            run_web_intel=not args.no_web,
        )
        print(json.dumps(res, indent=2, default=str))
    elif args.cmd == "sweep":
        res = orch.run_market_sweep()
        print(json.dumps(res, indent=2, default=str))
    elif args.cmd == "summary":
        print(json.dumps(store.get_summary(), indent=2, default=str))


if __name__ == "__main__":
    main()
