from __future__ import annotations

import sys
import tempfile
from pathlib import Path
import unittest

API_DIR = Path(__file__).resolve().parents[1]
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

from services.mandy.filing_extractor import FilingExtractorAgent, _classify_provider, _is_investment_vendor
from services.mandy.insights import analyze_provider_history, compute_peer_benchmarks, generate_institution_insights
from services.mandy.models import InstitutionRecord, IntelProfileRecord, MandateEventRecord, match_known_firms
from services.mandy.store import MandyStore
from services.mandy.synthesis import SynthesisScoringAgent
from services.mandy.web_intel import classify_headline, extract_mandate_size_usd, is_industry_survey_document


class TestMandyPipeline(unittest.TestCase):
    def test_provider_classification_filters_non_investment_vendors(self):
        self.assertFalse(_is_investment_vendor("McKinsey and Company INC", "MANAGEMENT CONSULTING"))
        self.assertFalse(_is_investment_vendor("Cherry Bekaert & Holland, LLP", "ACCOUNTING / AUDIT"))
        self.assertFalse(_is_investment_vendor("Skyline Construction INC", "CONSULTING"))
        self.assertEqual(_classify_provider("McKinsey and Company INC", "CONSULTING")[0], "other")

        self.assertEqual(_classify_provider("Cambridge Associates LLC", "INVESTMENT ADVISORY"), ("ocio", "Cambridge Associates"))
        self.assertEqual(_classify_provider("NEPC LLC", "INVESTMENT CONSULTING"), ("consultant", "NEPC"))
        self.assertEqual(_classify_provider("Segal Marco Advisors", "INVESTMENT CONSULTANT"), ("consultant", "Segal Marco Advisors"))
        self.assertEqual(_classify_provider("Loomis Sayles & Company", "INVESTMENT MANAGEMENT"), ("manager", "Loomis Sayles"))
        self.assertEqual(_classify_provider("Bank of New York Mellon", "CUSTODIAN TRUSTEE"), ("custodian", "Bank of New York"))

    def test_headline_classifier_handles_paywalled_trade_press(self):
        ev, conf, ents, size = classify_headline("Columbus, Ga., pension fund seeks investment consultant for $650 million portfolio")
        self.assertEqual(ev, "rfp")
        self.assertGreaterEqual(conf, 0.9)
        self.assertEqual(size, 650_000_000.0)

        ev2, _, ents2, _ = classify_headline("Midwest University Foundation hires Mercer as OCIO for $1.2 billion endowment")
        self.assertEqual(ev2, "ocio_hire")
        self.assertIn("Mercer", ents2)

        ev3, _, _, _ = classify_headline("OCIO firm Prime Buchholz names Daniel Ricci as president")
        self.assertEqual(ev3, "news")

        ev4, _, _, _ = classify_headline("Seattle Children's names new CIO", "Healthcare IT News")
        self.assertEqual(ev4, "news")

        ev5, _, _, _ = classify_headline("Cystic Fibrosis Foundation Names Adela Skenderasi as Chief Investment Officer")
        self.assertEqual(ev5, "cio_change")

        self.assertEqual(extract_mandate_size_usd("$1.25 billion mandate"), 1_250_000_000.0)
        self.assertEqual(extract_mandate_size_usd("$450M OCIO search"), 450_000_000.0)

    def test_sqlite_store_and_synthesis_scoring(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = MandyStore(sqlite_path=Path(tmp) / "mandy_test.db", force_sqlite=True)
            inst = InstitutionRecord(
                id="ein:123456789",
                name="Sample University Endowment",
                segment="endowment_foundation",
                sub_segment="university_endowment",
                ein="123456789",
                state="MA",
                aum_usd=1_200_000_000.0,
                aum_as_of_year=2024,
            )
            store.upsert_institutions([inst.to_row()])
            store.upsert_profile(
                IntelProfileRecord(
                    institution_id="ein:123456789",
                    investment_consultant="NEPC",
                    consultant_source="Form 990",
                    asset_allocation={"public_equity": 45.0, "fixed_income": 25.0, "private_equity": 30.0},
                ).to_row()
            )
            store.upsert_events([
                MandateEventRecord(
                    institution_id="ein:123456789",
                    institution_name="Sample University Endowment",
                    event_type="rfp",
                    headline="Sample University Endowment issues RFP for OCIO",
                    source_publication="Pensions & Investments",
                    published_date="2026-11-15",
                ).to_row()
            ])

            agent = SynthesisScoringAgent(store)
            res = agent.execute(institution_ids=["ein:123456789"])
            self.assertEqual(res["upserted"], 1)

            updated = store.get_institution("ein:123456789")
            prof = store.get_profile("ein:123456789")
            self.assertIsNotNone(updated)
            self.assertGreaterEqual(updated["opportunity_score"], 55.0)
            self.assertTrue(prof["active_rfp"])
            self.assertIn("Sample University Endowment", prof["dossier_summary"])
            self.assertIn("NEPC", prof["dossier_summary"])

    def test_known_firm_matching(self):
        firms = match_known_firms("Hired Cambridge Associates and replaced NEPC")
        self.assertIn("Cambridge Associates", firms)
        self.assertIn("NEPC", firms)

    def test_survey_pdf_guard(self):
        survey_firms = ["Cambridge Associates", "Mercer", "Commonfund", "Agility (Perella Weinberg)", "FEG Investment Advisors"]
        self.assertTrue(is_industry_survey_document("2025 Annual OCIO Survey", "Compare top providers", survey_firms))
        self.assertTrue(is_industry_survey_document("Endowment Report", "Some text", survey_firms))
        self.assertFalse(is_industry_survey_document("FY2025 ACFR", "Consultant: NEPC LLC; Manager: PIMCO", ["NEPC", "PIMCO"]))

    def test_multi_manager_sma_vs_ocio_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = MandyStore(sqlite_path=Path(tmp) / "mandy_sma.db", force_sqlite=True)
            fe = FilingExtractorAgent(store)
            inst = {
                "id": "dol:111111111:001",
                "name": "Example Corp Pension",
                "segment": "private_db",
                "aum_usd": 3_000_000_000.0,
                "aum_as_of_year": 2025,
                "raw_meta": {"ack_id": "ACK1"},
            }
            sch_c_map = {
                "ACK1": [
                    {"name": "J.P. Morgan Investment Management", "rel": "INVESTMENT MANAGER", "direct_comp": 500000.0, "indirect_comp": 0.0, "total_comp": 500000.0, "service_codes": ["27", "28", "51"]},
                    {"name": "Goldman Sachs Asset Management", "rel": "INVESTMENT MANAGER", "direct_comp": 450000.0, "indirect_comp": 0.0, "total_comp": 450000.0, "service_codes": ["28", "51"]},
                    {"name": "NISA Investment Advisors", "rel": "INVESTMENT MANAGER", "direct_comp": 900000.0, "indirect_comp": 0.0, "total_comp": 900000.0, "service_codes": ["28", "51"]},
                    {"name": "PIMCO", "rel": "INVESTMENT MANAGER", "direct_comp": 600000.0, "indirect_comp": 0.0, "total_comp": 600000.0, "service_codes": ["28", "51"]},
                    {"name": "Callan LLC", "rel": "CONSULTANT", "direct_comp": 350000.0, "indirect_comp": 0.0, "total_comp": 350000.0, "service_codes": ["27"]},
                    {"name": "State Street Bank", "rel": "CUSTODIAN", "direct_comp": 400000.0, "indirect_comp": 0.0, "total_comp": 400000.0, "service_codes": ["21"]},
                ]
            }
            prof = IntelProfileRecord(institution_id=inst["id"])
            fe._extract_private_db(inst, prof, sch_c_map=sch_c_map, parse_10k_footnotes=False)
            # Multi-manager plan with Callan consultant -> JPMorgan & GSAM stay sleeve managers, NOT total-plan OCIO
            self.assertIsNone(prof.current_ocio)
            self.assertEqual(prof.investment_consultant, "Callan")
            jpm = next(m for m in prof.incumbent_managers if m["name"] == "J.P. Morgan Asset Management")
            self.assertEqual(jpm["role"], "manager")

    def test_multi_year_insights_and_provider_churn(self):
        hist = [
            {"year": 2021, "aum_usd": 1.1e9, "return_pct": -1.5, "fee_bps": 32.0, "consultant": "NEPC", "managers": ["PIMCO", "LSV", "Wellington"]},
            {"year": 2022, "aum_usd": 1.0e9, "return_pct": -4.2, "fee_bps": 36.0, "consultant": "NEPC", "managers": ["PIMCO", "Loomis Sayles", "Acadian"]},
            {"year": 2023, "aum_usd": 1.05e9, "return_pct": 5.1, "fee_bps": 42.0, "consultant": "Meketa Investment Group", "managers": ["PIMCO", "NISA", "BlackRock", "Pzena"]},
            {"year": 2024, "aum_usd": 1.08e9, "return_pct": 3.4, "fee_bps": 46.0, "consultant": "Meketa Investment Group", "managers": ["PIMCO", "NISA", "BlackRock", "Causeway"]},
        ]
        pstats = analyze_provider_history(hist)
        self.assertEqual(len(pstats["consultant_switches"]), 1)
        self.assertEqual(pstats["consultant_switches"][0]["from"], "NEPC")
        self.assertEqual(pstats["consultant_switches"][0]["to"], "Meketa Investment Group")
        self.assertGreaterEqual(len(pstats["manager_additions"]) + len(pstats["manager_removals"]), 4)

        inst = {"id": "dol:999:001", "name": "Test Corp DB", "segment": "private_db", "aum_usd": 1.08e9, "aum_as_of_year": 2024}
        prof = {
            "institution_id": "dol:999:001",
            "investment_consultant": "Meketa Investment Group",
            "estimated_fee_bps": 46.0,
            "total_fees_usd": 4_968_000.0,
            "eroa_pct": 6.75,
            "funded_ratio_pct": 97.5,
            "historical_filings": hist,
            "incumbent_managers": [{"name": "PIMCO"}, {"name": "NISA"}, {"name": "BlackRock"}, {"name": "Causeway"}],
        }
        bench = compute_peer_benchmarks([(inst, prof)])["private_db"]
        insights, _ = generate_institution_insights(inst, prof, bench, [])
        cats = {i["category"] for i in insights}
        self.assertIn("performance", cats)
        self.assertIn("fees", cats)
        self.assertIn("provider_churn", cats)
        self.assertIn("funding_inflection", cats)


if __name__ == "__main__":
    unittest.main()
