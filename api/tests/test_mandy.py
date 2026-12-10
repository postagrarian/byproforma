from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

API_DIR = Path(__file__).resolve().parents[1]
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import mandy as mandy_router
from services.mandy.base import PoliteHttpClient
from services.mandy.bundling import build_entity_bundles
from services.mandy.fidelity import compute_fidelity_score
from services.mandy.filing_extractor import (
    FilingExtractorAgent,
    _classify_provider,
    _is_investment_vendor,
    extract_allocation_from_prose,
)
from services.mandy.insights import (
    analyze_provider_history,
    compute_peer_benchmarks,
    generate_institution_insights,
)
from services.mandy.models import (
    InstitutionRecord,
    IntelProfileRecord,
    MandateEventRecord,
    match_known_firms,
)
from services.mandy.orchestrator import MandyOrchestrator
from services.mandy.store import MandyStore
from services.mandy.synthesis import SynthesisScoringAgent
from services.mandy.web_intel import (
    WebIntelAgent,
    classify_headline,
    extract_mandate_size_usd,
    is_industry_survey_document,
)

SAMPLE_990_XML = b"""<?xml version="1.0" encoding="utf-8"?>
<Return xmlns="http://www.irs.gov/efile">
  <ReturnData>
    <IRS990>
      <WebsiteAddressTxt>example-endowment.org</WebsiteAddressTxt>
      <Form990PartVIISectionAGrp>
        <PersonNm>JANE DOE</PersonNm>
        <TitleTxt>CHIEF INVESTMENT OFFICER</TitleTxt>
        <ReportableCompFromOrgAmt>620000</ReportableCompFromOrgAmt>
      </Form990PartVIISectionAGrp>
      <ContractorCompensationGrp>
        <BusinessNameLine1Txt>CAMBRIDGE ASSOCIATES LLC</BusinessNameLine1Txt>
        <ServicesDesc>OCIO / INVESTMENT MANAGEMENT</ServicesDesc>
        <CompensationAmt>1850000</CompensationAmt>
      </ContractorCompensationGrp>
      <ContractorCompensationGrp>
        <BusinessNameLine1Txt>NORTHERN TRUST COMPANY</BusinessNameLine1Txt>
        <ServicesDesc>CUSTODY SERVICES</ServicesDesc>
        <CompensationAmt>210000</CompensationAmt>
      </ContractorCompensationGrp>
      <FeesForServicesInvstMgmntGrp>
        <TotalAmt>2400000</TotalAmt>
      </FeesForServicesInvstMgmntGrp>
      <InvestmentsPubTradedSecGrp><EOYAmt>550000000</EOYAmt></InvestmentsPubTradedSecGrp>
      <InvestmentsOtherSecuritiesGrp><EOYAmt>400000000</EOYAmt></InvestmentsOtherSecuritiesGrp>
      <CashNonInterestBearingGrp><EOYAmt>50000000</EOYAmt></CashNonInterestBearingGrp>
    </IRS990>
    <IRS990ScheduleD>
      <CYEndwmtFundGrp>
        <BeginningYearBalanceAmt>920000000</BeginningYearBalanceAmt>
        <InvestmentEarningsOrLossesAmt>92000000</InvestmentEarningsOrLossesAmt>
        <GrantsOrScholarshipsAmt>42000000</GrantsOrScholarshipsAmt>
        <AdministrativeExpensesAmt>2400000</AdministrativeExpensesAmt>
        <EndYearBalanceAmt>967600000</EndYearBalanceAmt>
      </CYEndwmtFundGrp>
    </IRS990ScheduleD>
  </ReturnData>
  <ReturnHeader>
    <TaxYr>2024</TaxYr>
  </ReturnHeader>
</Return>
"""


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

    def test_sqlite_store_cache_and_synthesis_scoring(self):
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
            self.assertNotIn("_has_recent_cio_change", prof)
            self.assertIn("Sample University Endowment", prof["dossier_summary"])
            self.assertIn("NEPC", prof["dossier_summary"])

            # Verify summary cache & name matcher
            summary = store.get_summary()
            self.assertEqual(summary["total_institutions"], 1)
            self.assertEqual(summary["enriched_count"], 1)
            matched = store.find_institution_by_name_match("Sample University Endowment opens search")
            self.assertIsNotNone(matched)
            self.assertEqual(matched["id"], "ein:123456789")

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

    def test_990_xml_parser_and_prose_allocation(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = MandyStore(sqlite_path=Path(tmp) / "mandy_xml.db", force_sqlite=True)
            fe = FilingExtractorAgent(store)
            inst = {
                "id": "ein:987654321",
                "name": "Example Endowment",
                "segment": "endowment_foundation",
                "aum_usd": 1_000_000_000.0,
                "aum_as_of_year": 2024,
            }
            prof = IntelProfileRecord(institution_id=inst["id"])
            contacts = []
            fe._parse_990_xml(inst, SAMPLE_990_XML, "https://example.org/990.xml", prof, contacts, is_latest=True)
            self.assertEqual(inst["website"], "https://example-endowment.org")
            self.assertEqual(prof.current_ocio, "Cambridge Associates")
            self.assertEqual(prof.custodian, "Northern Trust")
            self.assertEqual(prof.total_fees_usd, 2_400_000.0)
            self.assertEqual(len(contacts), 1)
            self.assertEqual(contacts[0].role_category, "cio")
            self.assertEqual(len(prof.historical_filings), 1)
            self.assertEqual(prof.historical_filings[0]["return_pct"], 10.0)

        alloc = extract_allocation_from_prose(
            "Target allocation: Public Equity: 42% Fixed Income: 23% Private Equity: 20% Real Estate: 10% Cash: 5%"
        )
        self.assertEqual(alloc["public_equity"], 42.0)
        self.assertEqual(alloc["private_equity"], 20.0)

    def test_thread_safe_http_client_sessions(self):
        client = PoliteHttpClient(min_interval_s=0.0)
        sessions = set()
        lock = threading.Lock()

        def _grab():
            with lock:
                sessions.add(id(client.session))

        threads = [threading.Thread(target=_grab) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(sessions), 4)

    def test_orchestrator_enrichment_and_router_endpoints(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = MandyStore(sqlite_path=Path(tmp) / "mandy_api.db", force_sqlite=True)
            inst = InstitutionRecord(
                id="ppd:testplan",
                name="Metro Public Pension System",
                segment="public_db",
                sub_segment="municipal_county_db",
                ppd_id="MetroPlan",
                state="OH",
                aum_usd=900_000_000.0,
                aum_as_of_year=2024,
                raw_meta={
                    "InvestmentConsultantName": "Callan LLC",
                    "ActFundedRatio_GASB": 0.92,
                    "InvestmentReturnAssumption_GASB": 0.07,
                    "InvestmentReturn_1yr": 0.082,
                    "EQTotal_Actl": 0.50,
                    "FITotal_Actl": 0.35,
                    "PETotal_Actl": 0.15,
                    "ppd_history": [
                        {"year": 2022, "aum_usd": 820e6, "return_pct": -3.1, "funded_ratio_pct": 88.0, "consultant_raw": "Callan LLC"},
                        {"year": 2023, "aum_usd": 860e6, "return_pct": 6.4, "funded_ratio_pct": 90.0, "consultant_raw": "Callan LLC"},
                        {"year": 2024, "aum_usd": 900e6, "return_pct": 8.2, "funded_ratio_pct": 92.0, "consultant_raw": "Callan LLC"},
                    ],
                },
            )
            store.upsert_institutions([inst.to_row()])

            orch = MandyOrchestrator(store=store)
            res = orch.run_enrichment(
                institution_ids=["ppd:testplan"],
                run_web_intel=False,
                download_990_xml=False,
                load_dol_sch_c=False,
            )
            self.assertEqual(res["target_count"], 1)
            self.assertEqual(res["filing_extractor"]["upserted"], 1)
            self.assertEqual(res["synthesis"]["upserted"], 1)

            app = FastAPI()
            app.include_router(mandy_router.router, prefix="/mandy")
            with patch.object(mandy_router, "_store", return_value=store):
                client = TestClient(app)
                r_sum = client.get("/mandy/summary")
                self.assertEqual(r_sum.status_code, 200)
                self.assertEqual(r_sum.json()["enriched_count"], 1)

                r_list = client.get("/mandy/institutions?sort_by=score_desc")
                self.assertEqual(r_list.status_code, 200)
                self.assertEqual(r_list.json()["total"], 1)

                r_csv = client.get("/mandy/export")
                self.assertEqual(r_csv.status_code, 200)
                self.assertIn("Metro Public Pension System", r_csv.text)

                r_dos = client.get("/mandy/institutions/ppd:testplan")
                self.assertEqual(r_dos.status_code, 200)
                self.assertEqual(r_dos.json()["profile"]["investment_consultant"], "Callan")
                self.assertIn("fidelity", r_dos.json())
                self.assertGreaterEqual(r_dos.json()["fidelity"]["score"], 50.0)

    def test_entity_bundling_and_fidelity_and_deep_dive(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = MandyStore(sqlite_path=Path(tmp) / "mandy_bundle.db", force_sqlite=True)
            ef = InstitutionRecord(
                id="ein:555666777",
                name="Acme Health System",
                segment="endowment_foundation",
                sub_segment="hospital_health_system",
                ein="555666777",
                state="OH",
                aum_usd=1_800_000_000.0,
                aum_as_of_year=2025,
                source_name="IRS EO BMF",
            )
            db = InstitutionRecord(
                id="dol:555666777:001",
                name="Acme Health System Retirement Plan",
                segment="private_db",
                sub_segment="corporate_db",
                ein="555666777",
                dol_plan_num="001",
                state="OH",
                aum_usd=950_000_000.0,
                aum_as_of_year=2025,
                source_name="DOL EFAST2 Form 5500",
                raw_meta={"sponsor_name": "Acme Health System"},
            )
            unrel = InstitutionRecord(
                id="ein:999888777",
                name="Independent Arts Foundation",
                segment="endowment_foundation",
                sub_segment="private_foundation",
                ein="999888777",
                state="CA",
                aum_usd=400_000_000.0,
                aum_as_of_year=2020,
                source_name="IRS EO BMF",
            )
            store.upsert_institutions([ef.to_row(), db.to_row(), unrel.to_row()])

            bundles = build_entity_bundles([ef.to_row(), db.to_row(), unrel.to_row()])
            self.assertEqual(bundles["ein:555666777"]["bundle_count"], 2)
            self.assertAlmostEqual(bundles["ein:555666777"]["bundle_aum_usd"], 2_750_000_000.0)
            self.assertEqual(bundles["ein:999888777"]["bundle_count"], 1)

            bundled_rows, total_bundled = store.list_institutions(bundle_related=True, sort_by="aum_desc")
            self.assertEqual(total_bundled, 2)
            self.assertEqual(bundled_rows[0]["id"], "ein:555666777")
            self.assertEqual(len(bundled_rows[0]["bundle_children"]), 1)

            low_fid = compute_fidelity_score(unrel.to_row())
            self.assertEqual(low_fid["grade"], "Low")

            # Deep dive with website override + mocked network calls
            orch = MandyOrchestrator(store=store)
            with patch.object(
                orch,
                "store",
                store,
            ), patch(
                "services.mandy.filing_extractor.FilingExtractorAgent.run",
                return_value={"processed": 2, "upserted": 2, "contacts_upserted": 0},
            ) as mock_fe, patch(
                "services.mandy.web_intel.WebIntelAgent.run",
                return_value={"processed": 2, "upserted": 0, "contacts_upserted": 0},
            ) as mock_wi:
                res = orch.run_deep_dive(
                    "ein:555666777",
                    website_url="acmehealth.org",
                    custom_query='"investment committee"',
                    include_related=True,
                )
                self.assertEqual(len(res["target_ids"]), 2)
                self.assertIn("dol:555666777:001", res["bundled_siblings_included"])
                mock_fe.assert_called_once()
                mock_wi.assert_called_once()
                self.assertTrue(mock_wi.call_args.kwargs.get("deep_dive"))
                self.assertEqual(mock_wi.call_args.kwargs.get("custom_query"), '"investment committee"')
                updated_ef = store.get_institution("ein:555666777")
                self.assertEqual(updated_ef["website"], "https://acmehealth.org")

            # Router test for POST /institutions/{id}/deep-dive
            app = FastAPI()
            app.include_router(mandy_router.router, prefix="/mandy")
            with patch.object(mandy_router, "_store", return_value=store), patch.object(
                mandy_router, "_dispatch_job", return_value=True
            ):
                client = TestClient(app)
                r_dd = client.post(
                    "/mandy/institutions/dol:555666777:001/deep-dive",
                    json={"website_url": "https://acmehealth.org", "include_related": True},
                )
                self.assertEqual(r_dd.status_code, 200)
                self.assertEqual(r_dd.json()["status"], "started")
                self.assertEqual(r_dd.json()["institution_id"], "dol:555666777:001")

    def test_competitor_analytics_wins_losses_growth_fees_and_jpm_highlight(self) -> None:
        from services.mandy.store_backends.analytics import aggregate_competitors, is_jpmorgan

        self.assertTrue(is_jpmorgan("J.P. Morgan Asset Management"))
        self.assertTrue(is_jpmorgan("Jp Morgan Investment Mgmt"))
        self.assertTrue(is_jpmorgan("JPMorgan Chase"))
        self.assertFalse(is_jpmorgan("Morgan Stanley (Graystone)"))

        rows = [
            (
                {
                    "id": "ein:100",
                    "name": "Alpha Foundation",
                    "segment": "endowment_foundation",
                    "sub_segment": "foundation",
                    "state": "NY",
                    "aum_usd": 600_000_000.0,
                    "opportunity_score": 82,
                },
                {
                    "current_ocio": "J.P. Morgan Asset Management",
                    "investment_consultant": "Callan",
                    "estimated_fee_bps": 22.0,
                    "return_1yr_pct": 9.5,
                    "return_5yr_pct": 7.8,
                    "incumbent_managers": [
                        {"name": "BlackRock", "role": "manager", "fee_usd": 300_000.0}
                    ],
                    "historical_filings": [
                        {"year": 2022, "aum_usd": 500_000_000.0, "ocio": "Mercer", "return_pct": 4.0},
                        {"year": 2023, "aum_usd": 550_000_000.0, "ocio": "J.P. Morgan Asset Management", "return_pct": 8.0},
                        {"year": 2024, "aum_usd": 600_000_000.0, "ocio": "J.P. Morgan Asset Management", "return_pct": 9.5},
                    ],
                },
            ),
            (
                {
                    "id": "dol:200:001",
                    "name": "Beta Corp DB",
                    "segment": "private_db",
                    "sub_segment": "corporate_db",
                    "state": "IL",
                    "aum_usd": 1_500_000_000.0,
                    "opportunity_score": 65,
                },
                {
                    "current_ocio": "Mercer",
                    "estimated_fee_bps": 16.0,
                    "return_1yr_pct": 6.0,
                    "return_5yr_pct": 5.5,
                    "historical_filings": [
                        {"year": 2023, "aum_usd": 1_400_000_000.0, "ocio": "Mercer"},
                        {"year": 2024, "aum_usd": 1_500_000_000.0, "ocio": "Mercer"},
                    ],
                },
            ),
        ]
        events = [
            {
                "event_type": "consultant_hire",
                "headline": "Gamma Pension hires Callan",
                "entities_mentioned": ["Callan"],
                "published_date": "2026-01-15",
                "institution_id": None,
                "institution_name": "Gamma Pension",
            },
            {
                "event_type": "termination",
                "headline": "Delta Endowment terminates Mercer as OCIO",
                "entities_mentioned": ["Mercer"],
                "published_date": "2026-02-01",
                "institution_id": None,
                "institution_name": "Delta Endowment",
            },
        ]

        comps_limited = aggregate_competitors(rows, events=events, limit=1)
        self.assertIn("J.P. Morgan Asset Management", {c["name"] for c in comps_limited})

        comps = aggregate_competitors(rows, events=events, limit=10)
        by_name = {c["name"]: c for c in comps}

        # J.P. Morgan must be included even when limit=2 and flagged is_jpmorgan=True
        self.assertIn("J.P. Morgan Asset Management", by_name)
        jpm = by_name["J.P. Morgan Asset Management"]
        self.assertTrue(jpm["is_jpmorgan"])
        self.assertEqual(jpm["wins_by_role"]["ocio"], 1)
        self.assertEqual(jpm["losses_by_role"]["ocio"], 0)
        self.assertEqual(jpm["net_wins"], 1)
        self.assertAlmostEqual(jpm["avg_aum_growth_1yr_pct"], 9.09, places=1)
        self.assertAlmostEqual(jpm["avg_return_5yr_pct"], 7.8, places=1)
        self.assertAlmostEqual(jpm["avg_fee_bps"], 22.0, places=1)
        self.assertIn("endowment_foundation", jpm["fees_by_segment"])
        self.assertIn("500_1000", jpm["fees_by_aum_tier"])

        # Mercer lost Alpha Foundation (filing) and Delta Endowment (press OCIO termination)
        mercer = by_name["Mercer"]
        self.assertFalse(mercer["is_jpmorgan"])
        self.assertEqual(mercer["losses_by_role"]["ocio"], 2)

        # Callan gained a consultant win from press event
        callan = by_name["Callan"]
        self.assertEqual(callan["wins_by_role"]["consultant"], 1)

    def test_report_pdfs_aggregation_sorted_by_recency(self) -> None:
        from services.mandy.store_backends.analytics import aggregate_report_pdfs

        rows = [
            (
                {
                    "id": "ein:1",
                    "name": "Alpha Endowment",
                    "segment": "endowment_foundation",
                    "state": "MA",
                    "aum_usd": 500_000_000.0,
                    "last_enriched_at": "2026-12-01T10:00:00Z",
                },
                {
                    "current_ocio": "J.P. Morgan Asset Management",
                    "citations": [
                        {
                            "field": "discovered_pdf",
                            "value": "2023 Audited Financial Statements",
                            "url": "https://alpha.org/wp-content/uploads/2023/11/2023-endowment-investment-report.pdf",
                            "source": "Serper PDF Discovery",
                        },
                        {
                            "field": "discovered_pdf",
                            "value": "Proxy Statement 2026",
                            "url": "https://alpha.org/wp-content/uploads/2026/01/proxy-statement.pdf",
                            "source": "Serper PDF Discovery",
                        },
                        {
                            "field": "discovered_pdf",
                            "value": "FY2025 Annual Investment Report",
                            "url": "https://alpha.org/wp-content/uploads/2026/02/fy25-report.pdf",
                            "source": "Serper PDF Discovery",
                        },
                        {
                            "field": "asset_allocation_pdf",
                            "value": "{'public_equity': 45.0}",
                            "url": "https://alpha.org/wp-content/uploads/2026/02/fy25-report.pdf",
                            "source": "PDF pp.[12] (FY2025 Annual Investment Report)",
                        },
                        {
                            "field": "discovered_pdf",
                            "value": "ProPublica Non-PDF Page",
                            "url": "https://projects.propublica.org/nonprofits/organizations/1",
                            "source": "Serper PDF Discovery",
                        },
                    ],
                },
            ),
        ]

        res = aggregate_report_pdfs(rows)
        self.assertEqual(res["total"], 2)
        self.assertEqual(res["parsed_count"], 1)
        # Most recent (2026-02) must come first, and duplicate URLs merged with parsed_intel=True
        self.assertEqual(res["items"][0]["report_date"], "2026-02")
        self.assertTrue(res["items"][0]["parsed_intel"])
        self.assertEqual(res["items"][0]["title"], "FY2025 Annual Investment Report")
        self.assertEqual(res["items"][1]["report_date"], "2023-11")

    def test_signal_noise_filtering_for_jobs_and_vendor_staffing(self) -> None:
        from services.mandy.utils import is_noisy_signal_headline
        from services.mandy.web_intel import classify_headline

        noisy = [
            ("City of Austin Hiring CTO, Deputy CIO for Technology Services", "GovTech"),
            ("PGIM hires Blackstone, AIG veteran for new head of insurance and strategic partnerships role", "Pensions & Investments"),
            ("Mid-Atlantic Advisor Hires Senior Investment Consultant", "FIN News"),
            ("Southwest 457 To Issue TPA RFP", "FIN News"),
            ("BlackRock hires Goldman exec to head OCIO unit", "Pensions & Investments"),
        ]
        for hl, pub in noisy:
            self.assertTrue(is_noisy_signal_headline(hl, "", pub), f"Expected noise: {hl}")
            ev_type, conf, _, _ = classify_headline(hl)
            self.assertEqual(ev_type, "news")
            self.assertLessEqual(conf, 0.25)

        real_signals = [
            ("Eli Lilly and Co. Selects Goldman Sachs for $25B OCIO Mandate", "ocio_hire"),
            ("McKnight Foundation Taps First CIO", "cio_change"),
            ("San Luis Obispo County Pension Trust plans consultant RFP", "rfp"),
        ]
        for hl, expected in real_signals:
            self.assertFalse(is_noisy_signal_headline(hl))
            ev_type, conf, _, _ = classify_headline(hl)
            self.assertEqual(ev_type, expected)
            self.assertGreater(conf, 0.7)


if __name__ == "__main__":
    unittest.main()
