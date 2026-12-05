from __future__ import annotations

import csv
import html as html_lib
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from services.mandy.base import BaseAgent, CACHE_DIR
from services.mandy.models import (
    ContactRecord,
    IntelProfileRecord,
    KNOWN_CUSTODIANS,
    NON_INVESTMENT_VENDOR_BLOCKLIST,
    PRIMARY_CONSULTANTS,
    SINGLE_SLEEVE_MANAGERS,
    classify_contact_role,
    match_known_firms,
)
from services.mandy.scouts import clean_org_name, _safe_float, _safe_int

# ── DOL Form 5500 Schedule C Federal Service Codes ───────────────────────────
# Official EBSA Form 5500 Schedule C service codes:
#   26 = Investment Evaluation             -> Consultant
#   27 = Investment Advisory (Plan)        -> Consultant / OCIO
#   28 = Investment Management             -> Investment Manager / OCIO
#   51 = Investment Management (Direct)    -> Investment Manager / OCIO
#   52 = Investment Management (Indirect)  -> Investment Manager / OCIO
#   21/22/23/25 = Custodian / Trustee / Directed Trustee / Depository
#   10 = Accounting / Audit, 11 = Actuarial, 29 = Legal (non-investment)
DOL_ADVISORY_CODES = {"26", "27"}
DOL_MGMT_CODES = {"28", "51", "52"}
DOL_CUSTODY_CODES = {"21", "22", "23", "25"}
DOL_INVESTMENT_CODES = DOL_ADVISORY_CODES | DOL_MGMT_CODES | DOL_CUSTODY_CODES
DOL_NON_INVESTMENT_ONLY_CODES = {"10", "11", "12", "13", "14", "15", "16", "17", "18", "19", "20", "29", "30", "37", "38", "49", "50", "57", "60", "62", "64", "71"}


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _find_text(elem: ET.Element, *local_names: str) -> Optional[str]:
    targets = set(local_names)
    for child in elem.iter():
        if _strip_ns(child.tag) in targets and child.text and child.text.strip():
            return child.text.strip()
    return None


def _is_investment_vendor(name: str, service_desc: str = "", dol_codes: Optional[Set[str]] = None) -> bool:
    """Strict gate keeping non-investment contractors (audit, actuarial, IT, construction, mgmt consulting) out."""
    codes = dol_codes or set()
    if codes:
        if codes & DOL_INVESTMENT_CODES:
            return True
        # When DOL codes are present and NONE are investment/custody codes (e.g., Aon/Mercer/WTW
        # acting strictly as Code 11 Actuary or Code 15 Recordkeeper), exclude from investment roster.
        if codes.issubset(DOL_NON_INVESTMENT_ONLY_CODES):
            return False

    name_low = (name or "").lower()
    svc_low = (service_desc or "").lower()
    if any(blk in name_low for blk in NON_INVESTMENT_VENDOR_BLOCKLIST):
        return False
    if match_known_firms(name):
        return True
    if any(cust.lower() in name_low for cust in KNOWN_CUSTODIANS):
        return True
    if any(bad in svc_low for bad in (
        "construct", "audit", "account", "tax ", "legal", "litigation", "staffing",
        "it consult", "technology", "software", "marketing", "fundrais", "printing",
        "billing", "medical", "clinical", "physician", "pharmacy", "insurance broker",
        "actuar",
    )):
        return False
    strict_inv_words = (
        "invest", "ocio", "asset mgmt", "asset management", "capital management",
        "portfolio", "endowment", "custod", "fiduciary", "private equity", "hedge fund",
        "fixed income", "wealth management", "fund manager", "investment advis", "investment consult",
    )
    combined = f"{name_low} {svc_low}"
    return any(k in combined for k in strict_inv_words)


def _classify_provider(
    name: str,
    service_desc: str = "",
    dol_codes: Optional[Set[str]] = None,
) -> Tuple[str, str]:
    """
    Classify a filing-disclosed vendor into (role, canonical_name).
    role in {'ocio', 'consultant', 'custodian', 'manager', 'other'}.
    Uses official DOL Schedule C service codes when available.
    """
    codes = dol_codes or set()
    if not _is_investment_vendor(name, service_desc, dol_codes=codes):
        return "other", clean_org_name(name)

    combined = f"{name} {service_desc}".strip()
    low = combined.lower()
    matched = match_known_firms(name)
    canon = matched[0] if matched else clean_org_name(name)

    # 1. Explicit custody role (DOL custody code without advisory/mgmt, or custodian name + custody text)
    is_custodian_name = any(cust.lower() in name.lower() for cust in KNOWN_CUSTODIANS)
    if (codes & DOL_CUSTODY_CODES) and not (codes & (DOL_ADVISORY_CODES | DOL_MGMT_CODES)):
        for cust in KNOWN_CUSTODIANS:
            if cust.lower() in name.lower():
                return "custodian", cust
        return "custodian", clean_org_name(name)
    if is_custodian_name and any(k in low for k in ("custod", "trust", "bank", "depository")) and not matched:
        for cust in KNOWN_CUSTODIANS:
            if cust.lower() in name.lower():
                return "custodian", cust

    # 2. Explicit OCIO / discretionary text
    if any(k in low for k in ("ocio", "outsourced cio", "outsourced chief investment", "discretionary investment")):
        return "ocio", canon

    # 3. DOL code-driven classification
    if codes:
        has_adv = bool(codes & DOL_ADVISORY_CODES)
        has_mgmt = bool(codes & DOL_MGMT_CODES)
        if has_adv and has_mgmt and canon not in SINGLE_SLEEVE_MANAGERS:
            return ("consultant" if canon in PRIMARY_CONSULTANTS else "ocio"), canon
        if has_adv and not has_mgmt:
            return "consultant", canon
        if has_mgmt:
            if matched and canon not in PRIMARY_CONSULTANTS and canon not in SINGLE_SLEEVE_MANAGERS:
                return "ocio", canon
            return "manager", canon

    # 4. Name/service fallback (Form 990 / 990-PF / uncoded filings)
    if matched:
        if canon in PRIMARY_CONSULTANTS:
            return "consultant", canon
        if canon in SINGLE_SLEEVE_MANAGERS:
            return "manager", canon
        return "ocio", canon
    if any(k in low for k in ("investment consult", "pension consult", "investment advis")):
        return "consultant", canon
    if any(k in low for k in ("invest", "asset mgmt", "asset management", "portfolio", "fund", "capital", "endowment")):
        return "manager", canon
    return "other", canon


def extract_allocation_from_prose(text: str) -> Dict[str, float]:
    """
    Deterministically extract asset-allocation percentages from 10-K pension footnotes,
    IPS documents, ACFRs, or audited financial statement PDFs.
    """
    if not text:
        return {}
    patterns = [
        ("public_equity", r"(?:public\s+equit(?:y|ies)|global\s+equit(?:y|ies)|equity\s+securities|equities|u\.?s\.?\s+equit(?:y|ies))\s*[:\-–]?\s*(\d{1,2}(?:\.\d+)?)\s*%"),
        ("fixed_income", r"(?:fixed\s+income|debt\s+securities|bonds|fixed\s+maturities|liability[\-\s]hedging|ldi)\s*[:\-–]?\s*(\d{1,2}(?:\.\d+)?)\s*%"),
        ("private_equity", r"(?:private\s+equity|private\s+capital|venture\s+capital|buyout)\s*[:\-–]?\s*(\d{1,2}(?:\.\d+)?)\s*%"),
        ("real_assets", r"(?:real\s+estate|real\s+assets|infrastructure|commodities)\s*[:\-–]?\s*(\d{1,2}(?:\.\d+)?)\s*%"),
        ("hedge_funds", r"(?:hedge\s+funds?|absolute\s+return|marketable\s+alternatives|diversifying\s+strategies)\s*[:\-–]?\s*(\d{1,2}(?:\.\d+)?)\s*%"),
        ("private_credit", r"(?:private\s+credit|private\s+debt|direct\s+lending)\s*[:\-–]?\s*(\d{1,2}(?:\.\d+)?)\s*%"),
        ("private_equity_alts", r"(?:alternatives?|other\s+investments?)\s*[:\-–]?\s*(\d{1,2}(?:\.\d+)?)\s*%"),
        ("cash_other", r"(?:cash\s*(?:&|and)?\s*(?:equivalents|short[\-\s]term)?|short[\-\s]term\s+investments?)\s*[:\-–]?\s*(\d{1,2}(?:\.\d+)?)\s*%"),
    ]
    found: Dict[str, float] = {}
    for bucket, pat in patterns:
        m = re.search(pat, text, re.I)
        if m:
            val = float(m.group(1))
            if 0.0 < val <= 100.0:
                found[bucket] = round(val, 1)
    total = sum(found.values())
    if len(found) >= 2 and 40.0 <= total <= 115.0:
        return found
    return {}


class FilingExtractorAgent(BaseAgent):
    """
    Stage 2 Agent #5 — Deterministic Public Filing Parser.

    Extracts verified OCIO/consultant/manager names, fees, asset allocation, funding ratios,
    and key officers from primary filings:
      - E&F & Nonprofit Insurers: ProPublica API v2 + IRS Form 990 AND 990-PF XML
        (Part VII/VIII contractors & fees, Sch D, Part II 990-PF FMV asset breakdown, Part X)
      - Public DB Pensions: Boston College CRR Public Plans Data (full investment & fee fields)
      - Private DB Pensions: DOL Form 5500 Schedule C (+ Federal Service Codes + Indirect Comp)
        + Schedule H + Schedule SB + SEC EDGAR 10-K XBRL + 10-K Pension Footnote HTML
      - Public Insurers: SEC EDGAR 10-K XBRL Company Facts + 10-K Investments Footnote HTML
    """

    agent_name = "FilingExtractorAgent"
    stage = "filing"

    def __init__(self, store, http=None):
        super().__init__(store, http=http)
        self._irs_xml_index: Optional[Dict[str, Tuple[int, str, str]]] = None
        self._dol_sch_c_cache: Dict[int, Dict[str, List[Dict[str, Any]]]] = {}

    # ── 1. E&F / Nonprofit Insurers: ProPublica + IRS Form 990 & 990-PF XML ──

    def _load_irs_xml_index(self, years: Tuple[int, ...] = (2025, 2024)) -> Dict[str, Tuple[int, str, str]]:
        if self._irs_xml_index is not None:
            return self._irs_xml_index
        idx: Dict[str, Tuple[int, str, str]] = {}
        for yr in years:
            cache_path = CACHE_DIR / f"irs_990_index_{yr}.csv"
            if not cache_path.exists():
                url = f"https://apps.irs.gov/pub/epostcard/990/xml/{yr}/index_{yr}.csv"
                resp = self.http.get(url, stream=True, timeout=120)
                if resp.status_code != 200:
                    continue
                tmp = cache_path.with_suffix(".csv.tmp")
                with tmp.open("wb") as f:
                    for chunk in resp.iter_content(chunk_size=1024 * 256):
                        if chunk:
                            f.write(chunk)
                tmp.replace(cache_path)
            if not cache_path.exists():
                continue
            with cache_path.open("r", encoding="utf-8", errors="replace", newline="") as f:
                rdr = csv.DictReader(f)
                for row in rdr:
                    ein = (row.get("EIN") or "").strip().zfill(9)
                    oid = (row.get("OBJECT_ID") or "").strip()
                    batch = (row.get("XML_BATCH_ID") or "").strip()
                    if ein and oid and batch and ein not in idx:
                        idx[ein] = (yr, batch, oid)
        self._irs_xml_index = idx
        return idx

    def _fetch_irs_990_xml(self, ein: str) -> Optional[Tuple[bytes, int, str]]:
        xml_cache = CACHE_DIR / "xml_990" / f"{ein}.xml"
        if xml_cache.exists():
            return xml_cache.read_bytes(), 2025, f"https://apps.irs.gov/pub/epostcard/990/xml/ ({ein})"

        idx = self._load_irs_xml_index()
        entry = idx.get(ein)
        if not entry:
            return None
        yr, batch, oid = entry
        batch_zip = CACHE_DIR / "xml_batches" / f"{batch}.zip"
        batch_zip.parent.mkdir(parents=True, exist_ok=True)
        if not batch_zip.exists():
            url = f"https://apps.irs.gov/pub/epostcard/990/xml/{yr}/{batch}.zip"
            resp = self.http.get(url, stream=True, timeout=180)
            if resp.status_code != 200:
                return None
            tmp = batch_zip.with_suffix(".zip.tmp")
            with tmp.open("wb") as f:
                for chunk in resp.iter_content(chunk_size=1024 * 512):
                    if chunk:
                        f.write(chunk)
            tmp.replace(batch_zip)

        target_name = f"{oid}_public.xml"
        try:
            with zipfile.ZipFile(batch_zip, "r") as zf:
                names = zf.namelist()
                match = next((n for n in names if n.endswith(target_name) or oid in n), None)
                if not match:
                    return None
                xml_bytes = zf.read(match)
            xml_cache.parent.mkdir(parents=True, exist_ok=True)
            xml_cache.write_bytes(xml_bytes)
            return xml_bytes, yr, f"https://apps.irs.gov/pub/epostcard/990/xml/{yr}/{batch}.zip#{target_name}"
        except Exception:
            return None

    def _parse_990_xml(
        self,
        inst: Dict[str, Any],
        xml_bytes: bytes,
        xml_url: str,
        profile: IntelProfileRecord,
        contacts: List[ContactRecord],
    ) -> None:
        """Parses BOTH IRS Form 990 and IRS Form 990-PF XML returns."""
        try:
            root = ET.fromstring(xml_bytes)
        except Exception:
            return

        is_990pf = any(_strip_ns(el.tag) == "IRS990PF" for el in root.iter())
        form_label = "IRS Form 990-PF" if is_990pf else "IRS Form 990"
        tax_yr = _safe_int(_find_text(root, "TaxYr")) or inst.get("aum_as_of_year")

        # 1) Website URL
        web = _find_text(root, "WebsiteAddressTxt")
        if web and web.upper() not in ("N/A", "NONE") and not inst.get("website"):
            if not web.startswith("http"):
                web = f"https://{web.lower()}"
            inst["website"] = web

        # 2) Highest-Paid Independent Contractors (990 Part VII Sec B + 990-PF Part VIII)
        inv_fees_total = 0.0
        for el in root.iter():
            tag = _strip_ns(el.tag)
            if tag in (
                "ContractorCompensationGrp",
                "CompensationOfHghstPdCntrct",
                "CompensationOfHghstPdCntrctGrp",
                "HighstPdCntrctGrp",
            ):
                vendor = (
                    _find_text(el, "BusinessNameLine1Txt", "BusinessNameLine1", "PersonNm")
                    or ""
                )
                service = _find_text(el, "ServicesDesc", "ServiceTypeTxt") or ""
                comp = _safe_float(_find_text(el, "CompensationAmt"))
                if not vendor:
                    continue
                role, canon = _classify_provider(vendor, service)
                if role == "other":
                    continue
                if comp:
                    inv_fees_total += comp

                if role == "ocio" and not profile.current_ocio:
                    profile.current_ocio = canon
                    profile.ocio_source = f"{form_label} Contractors ({tax_yr})"
                elif role == "consultant" and not profile.investment_consultant:
                    profile.investment_consultant = canon
                    profile.consultant_source = f"{form_label} Contractors ({tax_yr})"
                elif role == "custodian" and not profile.custodian:
                    profile.custodian = canon

                profile.incumbent_managers.append({
                    "name": canon,
                    "raw_name": clean_org_name(vendor),
                    "role": role,
                    "service_desc": service,
                    "fee_usd": comp,
                    "source": f"{form_label} ({tax_yr})",
                })
                profile.citations.append({
                    "field": f"contractor:{role}",
                    "value": f"{canon} (${comp:,.0f})" if comp else canon,
                    "source": f"{form_label} ({tax_yr})",
                    "url": xml_url,
                    "confidence": 0.96,
                })

            # 3) Officers / Key Employees (990 Part VII Sec A + 990-PF Part VIII)
            elif tag in ("Form990PartVIISectionAGrp", "OfficerDirTrstKeyEmplGrp"):
                person = _find_text(el, "PersonNm", "PersonFullName") or ""
                title = _find_text(el, "TitleTxt", "Title") or ""
                comp = _safe_float(_find_text(el, "ReportableCompFromOrgAmt", "CompensationAmt"))
                role_cat = classify_contact_role(title)
                if person and role_cat:
                    contacts.append(
                        ContactRecord(
                            institution_id=inst["id"],
                            full_name=clean_org_name(person),
                            title=clean_org_name(title),
                            role_category=role_cat,
                            compensation_usd=comp,
                            source_name=f"{form_label} Officers ({tax_yr})",
                            source_url=xml_url,
                            as_of_year=tax_yr,
                        )
                    )

            # 4) Form 990 Schedule D Part V — Endowment Funds
            elif tag == "CYEndwmtFundGrp":
                beg = _safe_float(_find_text(el, "BeginningYearBalanceAmt"))
                end = _safe_float(_find_text(el, "EndYearBalanceAmt"))
                grants = _safe_float(_find_text(el, "GrantsOrScholarshipsAmt")) or 0.0
                other_exp = _safe_float(_find_text(el, "OtherExpendituresAmt")) or 0.0
                admin_exp = _safe_float(_find_text(el, "AdministrativeExpensesAmt")) or 0.0
                if beg and beg > 0 and (grants + other_exp) > 0:
                    profile.spending_rate_pct = round(((grants + other_exp) / beg) * 100.0, 2)
                if admin_exp > 0 and (profile.total_fees_usd is None or admin_exp > profile.total_fees_usd):
                    profile.total_fees_usd = admin_exp
                if end and end > 0:
                    profile.citations.append({
                        "field": "endowment_balance",
                        "value": f"${end:,.0f}",
                        "source": f"IRS Form 990 Schedule D Part V ({tax_yr})",
                        "url": xml_url,
                        "confidence": 0.98,
                    })

        # 5) Form 990-PF Part II Balance Sheet — Exact FMV Asset Allocation
        if is_990pf:
            bs = next((el for el in root.iter() if _strip_ns(el.tag) == "Form990PFBalanceSheetsGrp"), None)
            if bs is not None:
                eq = _safe_float(_find_text(bs, "CorporateStockEOYFMVAmt", "CorporateStockEOYAmt")) or 0.0
                gov = _safe_float(_find_text(bs, "USAndStateGovtObligEOYFMVAmt", "USAndStateGovtObligEOYAmt")) or 0.0
                cbond = _safe_float(_find_text(bs, "CorporateBondsEOYFMVAmt", "CorporateBondsEOYAmt")) or 0.0
                fi = gov + cbond
                re_v = _safe_float(_find_text(bs, "InvestmentsLandEOYFMVAmt", "InvestmentsLandBldgEquipEOYAmt")) or 0.0
                alts = _safe_float(_find_text(bs, "InvestmentsOtherEOYFMVAmt", "InvestmentsOtherEOYAmt")) or 0.0
                cash = (
                    (_safe_float(_find_text(bs, "CashEOYFMVAmt", "CashEOYAmt")) or 0.0)
                    + (_safe_float(_find_text(bs, "SavingsAndTempCashInvstEOYFMVAmt", "SavingsAndTempCashInvstEOYAmt")) or 0.0)
                )
                tot_inv = eq + fi + re_v + alts + cash
                if tot_inv > 0:
                    alloc = {
                        "public_equity": round(eq / tot_inv * 100.0, 1),
                        "fixed_income": round(fi / tot_inv * 100.0, 1),
                        "real_assets": round(re_v / tot_inv * 100.0, 1),
                        "private_equity_alts": round(alts / tot_inv * 100.0, 1),
                        "cash_other": round(cash / tot_inv * 100.0, 1),
                    }
                    profile.asset_allocation = {k: v for k, v in alloc.items() if v > 0}
                    profile.allocation_as_of = str(tax_yr)
                    profile.citations.append({
                        "field": "asset_allocation",
                        "value": f"EQ {alloc['public_equity']}%, FI {alloc['fixed_income']}%, Alts {alloc['private_equity_alts']}%, RE {alloc['real_assets']}%, Cash {alloc['cash_other']}%",
                        "source": f"IRS Form 990-PF Part II Balance Sheet ({tax_yr})",
                        "url": xml_url,
                        "confidence": 0.96,
                    })

            pf_inv_fees = _safe_float(_find_text(root, "OtherProfFeesNetInvstIncmAmt"))
            if pf_inv_fees and pf_inv_fees > 0:
                profile.total_fees_usd = pf_inv_fees
            elif inv_fees_total > 0 and not profile.total_fees_usd:
                profile.total_fees_usd = inv_fees_total

            qual_dist = _safe_float(_find_text(root, "QualifyingDistributionsAmt"))
            fmv_nonchar = _safe_float(_find_text(root, "FMVAllOtherNoncharitableAstAmt", "NetVlNoncharitableAssetsAmt"))
            if qual_dist and fmv_nonchar and fmv_nonchar > 0:
                profile.spending_rate_pct = round((qual_dist / fmv_nonchar) * 100.0, 2)
        else:
            inv_mgmt_fee = None
            for el in root.iter():
                if _strip_ns(el.tag) == "FeesForServicesInvstMgmntGrp":
                    inv_mgmt_fee = _safe_float(_find_text(el, "TotalAmt"))
                    break
            if inv_mgmt_fee and inv_mgmt_fee > 0:
                profile.total_fees_usd = inv_mgmt_fee
            elif inv_fees_total > 0 and not profile.total_fees_usd:
                profile.total_fees_usd = inv_fees_total

            pub_sec = None
            other_sec = None
            cash_val = 0.0
            for el in root.iter():
                tag = _strip_ns(el.tag)
                if tag == "InvestmentsPubTradedSecGrp":
                    pub_sec = _safe_float(_find_text(el, "EOYAmt"))
                elif tag == "InvestmentsOtherSecuritiesGrp":
                    other_sec = _safe_float(_find_text(el, "EOYAmt"))
                elif tag in ("CashNonInterestBearingGrp", "SavingsAndTempCashInvstGrp"):
                    cash_val += _safe_float(_find_text(el, "EOYAmt")) or 0.0

            inv_total = (pub_sec or 0.0) + (other_sec or 0.0) + cash_val
            if inv_total > 0 and not profile.asset_allocation:
                profile.asset_allocation = {
                    "public_securities_990": round((pub_sec or 0.0) / inv_total * 100.0, 1),
                    "other_alternatives_990": round((other_sec or 0.0) / inv_total * 100.0, 1),
                    "cash_other": round(cash_val / inv_total * 100.0, 1),
                }
                profile.allocation_as_of = str(tax_yr)

        aum = inst.get("aum_usd") or 0.0
        if profile.total_fees_usd and aum > 0:
            profile.estimated_fee_bps = round((profile.total_fees_usd / aum) * 10000.0, 1)

    def _extract_ef_institution(
        self,
        inst: Dict[str, Any],
        profile: IntelProfileRecord,
        contacts: List[ContactRecord],
        download_990_xml: bool = True,
    ) -> None:
        ein = inst.get("ein")
        if not ein:
            return
        pp_url = f"https://projects.propublica.org/nonprofits/api/v2/organizations/{ein}.json"
        resp = self.http.get(pp_url, timeout=20)
        if resp.status_code == 200:
            data = resp.json()
            filings = data.get("filings_with_data") or []
            if filings:
                f0 = filings[0]
                tot_assets = _safe_float(f0.get("totassetsend"))
                if tot_assets and tot_assets > 0:
                    inst["aum_usd"] = tot_assets
                    inst["aum_as_of_year"] = _safe_int(f0.get("tax_prd_yr")) or inst.get("aum_as_of_year")
                inv_inc = _safe_float(f0.get("invstmntinc"))
                if inv_inc is not None and tot_assets and tot_assets > 0:
                    profile.citations.append({
                        "field": "propublica_990_summary",
                        "value": f"Assets ${tot_assets:,.0f}, InvInc ${inv_inc:,.0f}",
                        "source": f"ProPublica Nonprofit Explorer (FY{f0.get('tax_prd_yr')})",
                        "url": f"https://projects.propublica.org/nonprofits/organizations/{ein}",
                        "confidence": 0.95,
                    })

        if download_990_xml:
            xml_res = self._fetch_irs_990_xml(ein)
            if xml_res:
                xml_bytes, _yr, xml_url = xml_res
                self._parse_990_xml(inst, xml_bytes, xml_url, profile, contacts)

    # ── 2. Public DB Pensions: Public Plans Data Full Profile ────────────────

    def _extract_public_db(self, inst: Dict[str, Any], profile: IntelProfileRecord) -> None:
        meta = inst.get("raw_meta") or {}
        fy = inst.get("aum_as_of_year")
        ppd_url = "https://publicplansdata.org/public-plans-database/"

        cons_raw = (meta.get("InvestmentConsultantName") or "").strip()
        if cons_raw and not cons_raw.startswith("#") and cons_raw.lower() not in (
            "none", "n/a", "internal", "self", "other", "unknown", "#ref!", "#n/a"
        ):
            matched = match_known_firms(cons_raw)
            canon = matched[0] if matched else clean_org_name(cons_raw)
            profile.investment_consultant = canon
            profile.consultant_source = f"Public Plans Data (FY{fy})"
            profile.citations.append({
                "field": "investment_consultant",
                "value": canon,
                "source": f"Public Plans Data (FY{fy})",
                "url": ppd_url,
                "confidence": 0.95,
            })

        funded = _safe_float(meta.get("ActFundedRatio_GASB"))
        if funded is not None:
            profile.funded_ratio_pct = round(funded * 100.0 if funded <= 3.0 else funded, 2)

        disc = _safe_float(meta.get("InvestmentReturnAssumption_GASB"))
        if disc is not None:
            profile.discount_rate_pct = round(disc * 100.0 if disc <= 0.5 else disc, 2)
            profile.eroa_pct = profile.discount_rate_pct

        for src_k, dst_k in (
            ("InvestmentReturn_1yr", "return_1yr_pct"),
            ("InvestmentReturn_5yr", "return_5yr_pct"),
            ("InvestmentReturn_10yr", "return_10yr_pct"),
        ):
            v = _safe_float(meta.get(src_k))
            if v is not None:
                setattr(profile, dst_k, round(v * 100.0 if abs(v) <= 1.0 else v, 2))

        eq = _safe_float(meta.get("EQTotal_Actl")) or 0.0
        fi = _safe_float(meta.get("FITotal_Actl")) or 0.0
        pe = _safe_float(meta.get("PETotal_Actl")) or 0.0
        hf = _safe_float(meta.get("Hedge_Actl")) or 0.0
        pd_val = _safe_float(meta.get("PrivateDebt_Actl")) or 0.0
        re_val = (
            (_safe_float(meta.get("RECore_Actl")) or 0.0)
            + (_safe_float(meta.get("REIT_Actl")) or 0.0)
            + (_safe_float(meta.get("REMisc_Actl")) or 0.0)
            + (_safe_float(meta.get("COMDTotal_Actl")) or 0.0)
        )
        cash_other = (_safe_float(meta.get("CashTotal_Actl")) or 0.0) + (_safe_float(meta.get("AltMiscTotal_Actl")) or 0.0)
        total_w = eq + fi + pe + hf + pd_val + re_val + cash_other
        if total_w > 0.05:
            scale = 100.0 if total_w <= 1.5 else 1.0
            alloc = {
                "public_equity": round(eq * scale, 1),
                "fixed_income": round(fi * scale, 1),
                "private_equity": round(pe * scale, 1),
                "real_assets": round(re_val * scale, 1),
                "hedge_funds": round(hf * scale, 1),
                "private_credit": round(pd_val * scale, 1),
                "cash_other": round(cash_other * scale, 1),
            }
            profile.asset_allocation = {k: v for k, v in alloc.items() if v > 0}
            profile.allocation_as_of = str(fy) if fy else None

        fee_parts = [_safe_float(meta.get(k)) for k in ("EQTotal_Fee", "FITotal_Fee", "PETotal_Fee", "AltMiscTotal_Fee", "CashTotal_Fee")]
        fee_vals = [x for x in fee_parts if x is not None and x > 0]
        if fee_vals:
            total_fees = sum(fee_vals) * 1000.0
            profile.total_fees_usd = total_fees
            if inst.get("aum_usd"):
                profile.estimated_fee_bps = round(total_fees / inst["aum_usd"] * 10000.0, 1)

    # ── 3. Private DB Pensions: DOL Sch C (+ Federal Service Codes) + SEC 10-K ─

    def _download_dol_file(self, stem: str, year: int = 2025) -> Optional[Path]:
        for yr in (year, year - 1):
            fname = f"{stem}_{yr}_Latest.zip"
            p = CACHE_DIR / fname
            if not p.exists():
                url = f"https://askebsa.dol.gov/FOIA%20Files/{yr}/Latest/{fname}"
                resp = self.http.get(url, stream=True, timeout=180)
                if resp.status_code == 200:
                    tmp = p.with_suffix(".zip.tmp")
                    with tmp.open("wb") as f:
                        for chunk in resp.iter_content(chunk_size=1024 * 512):
                            if chunk:
                                f.write(chunk)
                    tmp.replace(p)
            if p.exists():
                return p
        return None

    def _load_dol_sch_c(self, year: int = 2025, target_acks: Optional[Set[str]] = None) -> Dict[str, List[Dict[str, Any]]]:
        """
        Load Schedule C Part 1 Item 2 joined with Federal Service Codes
        (F_SCH_C_PART1_ITEM2_CODES) on (ACK_ID, ROW_ORDER) + Direct & Indirect Comp.
        """
        if year in self._dol_sch_c_cache and target_acks is None:
            return self._dol_sch_c_cache[year]

        codes_by_ack_row: Dict[Tuple[str, str], Set[str]] = {}
        codes_zip = self._download_dol_file("F_SCH_C_PART1_ITEM2_CODES", year=year)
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

        zip_path = self._download_dol_file("F_SCH_C_PART1_ITEM2", year=year)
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
                    direct = _safe_float(row.get("PROVIDER_OTHER_DIRECT_COMP_AMT")) or 0.0
                    indirect = _safe_float(row.get("PROV_OTHER_TOT_IND_COMP_AMT")) or 0.0
                    by_ack.setdefault(ack, []).append({
                        "name": prov_name,
                        "rel": (row.get("PROVIDER_OTHER_RELATION") or "").strip(),
                        "direct_comp": direct,
                        "indirect_comp": indirect,
                        "total_comp": direct + indirect,
                        "service_codes": sorted(codes),
                    })
        if target_acks is None:
            self._dol_sch_c_cache[year] = by_ack
        return by_ack

    def _fetch_sec_10k_footnote_text(self, cik: str, keywords: Tuple[str, ...]) -> Tuple[Optional[str], Optional[str]]:
        """
        Fetch the latest 10-K primary HTML from SEC EDGAR and return a clean text window
        around the pension or investments footnote (zero extra cost, deterministic).
        """
        cik_pad = cik.zfill(10)
        sub_url = f"https://data.sec.gov/submissions/CIK{cik_pad}.json"
        try:
            r = self.http.get(sub_url, timeout=20)
            if r.status_code != 200:
                return None, None
            recent = (r.json().get("filings") or {}).get("recent") or {}
            forms = recent.get("form") or []
            accns = recent.get("accessionNumber") or []
            docs = recent.get("primaryDocument") or []
            doc_url = None
            for form, accn, doc in zip(forms, accns, docs):
                if form == "10-K" and accn and doc:
                    doc_url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accn.replace('-', '')}/{doc}"
                    break
            if not doc_url:
                return None, None

            r_doc = self.http.get(doc_url, timeout=30)
            if r_doc.status_code != 200:
                return None, None
            raw = r_doc.text
            text = re.sub(r"<[^>]+>", " ", raw)
            text = html_lib.unescape(re.sub(r"\s+", " ", text))

            windows: List[str] = []
            low = text.lower()
            for kw in keywords:
                pos = 0
                for _ in range(3):
                    idx = low.find(kw.lower(), pos)
                    if idx == -1:
                        break
                    windows.append(text[max(0, idx - 400) : min(len(text), idx + 3500)])
                    pos = idx + 3500
                    if len(windows) >= 4:
                        break
                if len(windows) >= 4:
                    break
            return ("\n...\n".join(windows) if windows else None), doc_url
        except Exception:
            return None, None

    def _extract_private_db(
        self,
        inst: Dict[str, Any],
        profile: IntelProfileRecord,
        sch_c_map: Optional[Dict[str, List[Dict[str, Any]]]] = None,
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
            pooled = (sch_h.get("cct") or 0.0) + (sch_h.get("psa") or 0.0) + (sch_h.get("master_trust") or 0.0) + (sch_h.get("reg_inv_co") or 0.0)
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
                profile.funded_ratio_pct = round(sch_sb["mkt_val_assets"] / sch_sb["funding_target_amt"] * 100.0, 2)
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

            # Multi-manager SMA vs Total-Plan OCIO guard:
            # On multi-manager Schedule C plans (>=5 investment providers) with a separate
            # consultant or dispersed fees, a single-sleeve SMA manager (e.g. JPMorgan AM,
            # GSAM, BlackRock) should stay role='manager' unless explicitly labelled OCIO
            # or capturing >=50% of disclosed investment fees without a separate consultant.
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
                profile.incumbent_managers.append({
                    "name": canon,
                    "raw_name": clean_org_name(p["name"]),
                    "role": effective_role,
                    "service_desc": p.get("rel", ""),
                    "service_codes": sorted(codes),
                    "fee_usd": comp if comp > 0 else None,
                    "direct_fee_usd": p.get("direct_comp") or None,
                    "indirect_fee_usd": p.get("indirect_comp") or None,
                    "source": f"DOL Form 5500 Sch. C ({fy})",
                })
            if total_c_fees > 0 and (profile.total_fees_usd is None or total_c_fees > profile.total_fees_usd):
                profile.total_fees_usd = total_c_fees
                if inst.get("aum_usd"):
                    profile.estimated_fee_bps = round(total_c_fees / inst["aum_usd"] * 10000.0, 1)
            if profile.incumbent_managers:
                profile.citations.append({
                    "field": "service_providers",
                    "value": f"{len(profile.incumbent_managers)} investment providers from Schedule C + DOL service codes",
                    "source": f"DOL Form 5500 Schedule C ({fy})",
                    "url": "https://www.efast.dol.gov/5500Search/",
                    "confidence": 0.97,
                })

        cik = inst.get("cik")
        if cik:
            self._extract_sec_db_facts(cik, profile, parse_10k_footnotes=parse_10k_footnotes)

    def _extract_sec_db_facts(self, cik: str, profile: IntelProfileRecord, parse_10k_footnotes: bool = True) -> None:
        url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik.zfill(10)}.json"
        resp = self.http.get(url, timeout=25)
        if resp.status_code == 200:
            us_gaap = (resp.json().get("facts") or {}).get("us-gaap") or {}

            def _latest(tag: str, unit: str = "USD") -> Optional[Tuple[float, str]]:
                items = ((us_gaap.get(tag) or {}).get("units") or {}).get(unit) or []
                if not items:
                    return None
                ten_k = [x for x in items if x.get("form") in ("10-K", "10-K/A")] or items
                ten_k.sort(key=lambda x: (x.get("end") or "", x.get("filed") or ""), reverse=True)
                v = _safe_float(ten_k[0].get("val"))
                return (v, ten_k[0].get("end", "")) if v is not None else None

            fv = _latest("DefinedBenefitPlanFairValueOfPlanAssets", "USD")
            pbo = _latest("DefinedBenefitPlanBenefitObligation", "USD")
            if fv and pbo and pbo[0] > 0 and profile.funded_ratio_pct is None:
                profile.funded_ratio_pct = round((fv[0] / pbo[0]) * 100.0, 2)
                profile.citations.append({
                    "field": "funded_ratio",
                    "value": f"{profile.funded_ratio_pct}% (FV ${fv[0]:,.0f} / PBO ${pbo[0]:,.0f})",
                    "source": f"SEC 10-K XBRL ({fv[1]})",
                    "url": f"https://www.sec.gov/edgar/browse/?CIK={cik}",
                    "confidence": 0.98,
                })

            disc = _latest("DefinedBenefitPlanAssumptionsUsedCalculatingBenefitObligationDiscountRate", "pure")
            if disc and profile.discount_rate_pct is None:
                profile.discount_rate_pct = round(disc[0] * 100.0 if disc[0] < 1 else disc[0], 2)

            eroa = _latest("DefinedBenefitPlanAssumptionsUsedCalculatingNetPeriodicBenefitCostExpectedLongTermReturnOnAssets", "pure")
            if eroa and profile.eroa_pct is None:
                profile.eroa_pct = round(eroa[0] * 100.0 if eroa[0] < 1 else eroa[0], 2)

        if parse_10k_footnotes:
            alloc = profile.asset_allocation or {}
            needs_lookthrough = (not alloc) or (alloc.get("pooled_funds_master_trust", 0) >= 60.0)
            if needs_lookthrough:
                fn_text, doc_url = self._fetch_sec_10k_footnote_text(
                    cik, ("target allocation", "plan assets", "defined benefit pension")
                )
                if fn_text:
                    parsed_alloc = extract_allocation_from_prose(fn_text)
                    if parsed_alloc:
                        profile.asset_allocation = parsed_alloc
                        profile.allocation_as_of = "10-K"
                        profile.citations.append({
                            "field": "asset_allocation_10k_lookthrough",
                            "value": str(parsed_alloc),
                            "source": "SEC 10-K Pension Footnote",
                            "url": doc_url,
                            "confidence": 0.88,
                        })
                    for firm in match_known_firms(fn_text):
                        if not any(m.get("name") == firm for m in profile.incumbent_managers):
                            profile.incumbent_managers.append({
                                "name": firm,
                                "raw_name": firm,
                                "role": "manager",
                                "service_desc": "Disclosed in SEC 10-K Pension Footnote",
                                "fee_usd": None,
                                "source": "SEC 10-K",
                            })

    # ── 4. Insurance Companies: SEC 10-K Facts + Footnote or Form 990 ────────

    def _extract_insurance(
        self,
        inst: Dict[str, Any],
        profile: IntelProfileRecord,
        contacts: List[ContactRecord],
        download_990_xml: bool = True,
        parse_10k_footnotes: bool = True,
    ) -> None:
        if inst.get("ein") and not inst.get("cik"):
            self._extract_ef_institution(inst, profile, contacts, download_990_xml=download_990_xml)
            return

        cik = inst.get("cik")
        if not cik:
            return
        url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik.zfill(10)}.json"
        resp = self.http.get(url, timeout=25)
        if resp.status_code == 200:
            us_gaap = (resp.json().get("facts") or {}).get("us-gaap") or {}

            def _latest_usd(*tags: str) -> Tuple[Optional[float], Optional[str]]:
                for t in tags:
                    items = ((us_gaap.get(t) or {}).get("units") or {}).get("USD") or []
                    if not items:
                        continue
                    ten_k = [x for x in items if x.get("form") in ("10-K", "10-K/A")] or items
                    ten_k.sort(key=lambda x: (x.get("end") or "", x.get("filed") or ""), reverse=True)
                    v = _safe_float(ten_k[0].get("val"))
                    if v is not None and v > 0:
                        return v, ten_k[0].get("end", "")
                return None, None

            fixed_mat, dt1 = _latest_usd("AvailableForSaleSecuritiesDebtSecurities", "MarketableSecuritiesFixedMaturities", "DebtSecuritiesAvailableForSaleExcludingAccruedInterest")
            equities, _ = _latest_usd("EquitySecuritiesFvNi", "MarketableEquitySecurities", "EquitySecuritiesWithoutReadilyDeterminableFairValueAmount")
            short_term, _ = _latest_usd("ShortTermInvestments", "CashAndCashEquivalentsAtCarryingValue")
            other_inv, _ = _latest_usd("OtherInvestments", "OtherLongTermInvestments")
            net_inv_inc, dt_inc = _latest_usd("NetInvestmentIncome", "InvestmentIncomeNet")
            tot_inv, dt_tot = _latest_usd("Investments")

            base_total = (fixed_mat or 0.0) + (equities or 0.0) + (short_term or 0.0) + (other_inv or 0.0)
            if base_total > 0:
                alloc = {
                    "fixed_income": round((fixed_mat or 0.0) / base_total * 100.0, 1),
                    "public_equity": round((equities or 0.0) / base_total * 100.0, 1),
                    "private_equity_alts": round((other_inv or 0.0) / base_total * 100.0, 1),
                    "cash_other": round((short_term or 0.0) / base_total * 100.0, 1),
                }
                profile.asset_allocation = {k: v for k, v in alloc.items() if v > 0}
                profile.allocation_as_of = (dt1 or dt_tot or "")[:4] or None

            denom = tot_inv or base_total or inst.get("aum_usd") or 0.0
            if net_inv_inc and denom > 0:
                profile.net_inv_yield_pct = round((net_inv_inc / denom) * 100.0, 2)
                profile.citations.append({
                    "field": "general_account_yield",
                    "value": f"Net Investment Yield {profile.net_inv_yield_pct}% (NII ${net_inv_inc:,.0f})",
                    "source": f"SEC 10-K XBRL ({dt_inc or dt_tot})",
                    "url": f"https://www.sec.gov/edgar/browse/?CIK={cik}",
                    "confidence": 0.95,
                })

        if parse_10k_footnotes:
            fn_text, doc_url = self._fetch_sec_10k_footnote_text(
                cik, ("investment manager", "external investment", "asset manager", "investment advisory")
            )
            if fn_text:
                for firm in match_known_firms(fn_text):
                    if not profile.current_ocio:
                        profile.current_ocio = firm
                        profile.ocio_source = "SEC 10-K Investments Disclosure"
                    if not any(m.get("name") == firm for m in profile.incumbent_managers):
                        profile.incumbent_managers.append({
                            "name": firm,
                            "raw_name": firm,
                            "role": "manager",
                            "service_desc": "Disclosed in SEC 10-K Investments section",
                            "fee_usd": None,
                            "source": "SEC 10-K",
                        })
                        profile.citations.append({
                            "field": "external_insurance_manager",
                            "value": firm,
                            "source": "SEC 10-K Investments Disclosure",
                            "url": doc_url,
                            "confidence": 0.90,
                        })

    # ── Batch Execution ──────────────────────────────────────────────────────

    def run(
        self,
        institution_ids: Optional[List[str]] = None,
        segment: Optional[str] = None,
        limit: int = 25,
        download_990_xml: bool = True,
        load_dol_sch_c: bool = True,
        parse_10k_footnotes: bool = True,
    ) -> Dict[str, Any]:
        if institution_ids:
            insts = [x for iid in institution_ids if (x := self.store.get_institution(iid))]
        else:
            insts, _ = self.store.list_institutions(segment=segment, sort_by="aum_desc", limit=limit)

        sch_c_map: Dict[str, List[Dict[str, Any]]] = {}
        if load_dol_sch_c:
            target_acks = {
                (i.get("raw_meta") or {}).get("ack_id")
                for i in insts
                if i.get("segment") == "private_db" and (i.get("raw_meta") or {}).get("ack_id")
            }
            if target_acks:
                sch_c_map = self._load_dol_sch_c(year=2025, target_acks=target_acks)

        processed = 0
        profiles_written = 0
        contacts_written = 0

        for inst in insts:
            processed += 1
            existing = self.store.get_profile(inst["id"]) or {}
            profile = IntelProfileRecord(
                institution_id=inst["id"],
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
            )
            contacts: List[ContactRecord] = []

            seg = inst.get("segment")
            if seg == "endowment_foundation":
                self._extract_ef_institution(inst, profile, contacts, download_990_xml=download_990_xml)
            elif seg == "public_db":
                self._extract_public_db(inst, profile)
            elif seg == "private_db":
                self._extract_private_db(inst, profile, sch_c_map=sch_c_map, parse_10k_footnotes=parse_10k_footnotes)
            elif seg == "insurance":
                self._extract_insurance(inst, profile, contacts, download_990_xml=download_990_xml, parse_10k_footnotes=parse_10k_footnotes)

            seen_m = set()
            dedup_m = []
            for m in profile.incumbent_managers:
                k = (m.get("name"), m.get("role"))
                if k not in seen_m:
                    seen_m.add(k)
                    dedup_m.append(m)
            profile.incumbent_managers = dedup_m

            self.store.upsert_profile(profile.to_row())
            profiles_written += 1

            if contacts:
                contacts_written += self.store.upsert_contacts([c.to_row() for c in contacts])

            inst["enrichment_status"] = "filing_extracted"
            self.store.upsert_institutions([inst])

        return {
            "processed": processed,
            "upserted": profiles_written,
            "contacts_upserted": contacts_written,
        }
