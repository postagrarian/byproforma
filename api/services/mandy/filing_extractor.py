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


def _merge_history_year(
    history: List[Dict[str, Any]],
    year: int,
    updates: Dict[str, Any],
) -> None:
    """Upsert/merge a single filing year into profile.historical_filings (sorted asc)."""
    if not year or year < 2000 or year > 2030:
        return
    target = next((h for h in history if int(h.get("year") or 0) == int(year)), None)
    if target is None:
        target = {"year": int(year)}
        history.append(target)
    for k, v in updates.items():
        if v is None:
            continue
        if k == "managers" and isinstance(v, list):
            existing = list(target.get("managers") or [])
            for m in v:
                if m and m not in existing:
                    existing.append(m)
            if existing:
                target["managers"] = existing
        elif k not in target or target[k] is None:
            target[k] = v
        elif k in ("return_pct", "funded_ratio_pct", "fee_bps", "fee_usd", "ocio", "consultant"):
            # Allow higher-precision XML/DOL/PPD values to populate
            target[k] = v
    history.sort(key=lambda x: int(x.get("year") or 0))


class FilingExtractorAgent(BaseAgent):
    """
    Stage 2 Agent #5 — Deep Multi-Year Deterministic Public Filing Parser.

    Extracts verified current AND multi-year historical (3-10 yrs) AUM, returns, fees,
    funding ratios, asset allocations, and OCIO/consultant/manager rosters:
      - E&F & Nonprofit Insurers: ProPublica multi-year API (6 yrs) + IRS Form 990/990-PF XML
        (5-year Schedule D Part V endowment performance + multi-year Part VII/VIII contractor
        history across 2022-2025 for provider switches & tenure)
      - Public DB Pensions: Boston College CRR Public Plans Data (10-year history FY2016-FY2025)
      - Private DB Pensions: Multi-year DOL Form 5500 Schedule C (+ Federal Service Codes +
        Indirect Comp), Schedule H (annual net return % & fees), & Schedule SB across 2022-2025
        + 5-year SEC EDGAR 10-K XBRL pension series & multi-year 10-K footnotes (last 3 10-Ks)
      - Public Insurers: 5-year SEC EDGAR 10-K XBRL general-account yield/mix series +
        last 3 annual 10-K Investments footnotes
    """

    agent_name = "FilingExtractorAgent"
    stage = "filing"

    def __init__(self, store, http=None):
        super().__init__(store, http=http)
        self._irs_xml_index_multi: Optional[Dict[str, List[Tuple[int, str, str]]]] = None
        self._dol_sch_c_cache: Dict[int, Dict[str, List[Dict[str, Any]]]] = {}
        self._ppd_bulk_cache: Optional[Dict[str, List[Dict[str, Any]]]] = None

    # ── 1. E&F / Nonprofit Insurers: Multi-Year ProPublica + IRS 990/990-PF XML ─

    def _load_irs_xml_index_multi(
        self, years: Tuple[int, ...] = (2025, 2024, 2023, 2022)
    ) -> Dict[str, List[Tuple[int, str, str]]]:
        """Map EIN -> list of (filing_year, zip_batch_id, object_id) newest-first."""
        if self._irs_xml_index_multi is not None:
            return self._irs_xml_index_multi
        idx: Dict[str, List[Tuple[int, str, str]]] = {}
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
            seen_yr: Set[str] = set()
            with cache_path.open("r", encoding="utf-8", errors="replace", newline="") as f:
                rdr = csv.DictReader(f)
                for row in rdr:
                    ein = (row.get("EIN") or "").strip().zfill(9)
                    oid = (row.get("OBJECT_ID") or "").strip()
                    batch = (row.get("XML_BATCH_ID") or "").strip()
                    if ein and oid and batch and ein not in seen_yr:
                        seen_yr.add(ein)
                        idx.setdefault(ein, []).append((yr, batch, oid))
        self._irs_xml_index_multi = idx
        return idx

    def _load_irs_xml_index(self, years: Tuple[int, ...] = (2025, 2024)) -> Dict[str, Tuple[int, str, str]]:
        multi = self._load_irs_xml_index_multi(years=years)
        return {ein: entries[0] for ein, entries in multi.items() if entries}

    def _fetch_irs_990_xml_entry(self, ein: str, yr: int, batch: str, oid: str) -> Optional[Tuple[bytes, int, str]]:
        xml_cache = CACHE_DIR / "xml_990" / f"{ein}_{yr}_{oid}.xml"
        if xml_cache.exists():
            return xml_cache.read_bytes(), yr, f"https://apps.irs.gov/pub/epostcard/990/xml/{yr}/{batch}.zip#{oid}_public.xml"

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

    def _fetch_irs_990_xml(self, ein: str) -> Optional[Tuple[bytes, int, str]]:
        multi = self._load_irs_xml_index_multi()
        entries = multi.get(ein)
        if not entries:
            return None
        return self._fetch_irs_990_xml_entry(ein, *entries[0])

    def _fetch_irs_990_xml_history(self, ein: str, max_years: int = 3) -> List[Tuple[bytes, int, str]]:
        """Fetch up to `max_years` historical 990/990-PF XMLs for an EIN (newest first)."""
        multi = self._load_irs_xml_index_multi()
        entries = (multi.get(ein) or [])[:max_years]
        results: List[Tuple[bytes, int, str]] = []
        for yr, batch, oid in entries:
            res = self._fetch_irs_990_xml_entry(ein, yr, batch, oid)
            if res:
                results.append(res)
        return results

    def _parse_990_xml(
        self,
        inst: Dict[str, Any],
        xml_bytes: bytes,
        xml_url: str,
        profile: IntelProfileRecord,
        contacts: List[ContactRecord],
        is_latest: bool = True,
    ) -> None:
        """
        Parses BOTH IRS Form 990 and IRS Form 990-PF XML returns.
        When `is_latest=True`, populates current profile fields + 5-year Schedule D endowment table.
        For all years (latest & historical), records per-year provider roster, fees & returns
        into `profile.historical_filings` for switch/churn & tenure analysis.
        """
        try:
            root = ET.fromstring(xml_bytes)
        except Exception:
            return

        is_990pf = any(_strip_ns(el.tag) == "IRS990PF" for el in root.iter())
        form_label = "IRS Form 990-PF" if is_990pf else "IRS Form 990"
        tax_yr = _safe_int(_find_text(root, "TaxYr")) or inst.get("aum_as_of_year")

        # 1) Website URL (latest only)
        if is_latest:
            web = _find_text(root, "WebsiteAddressTxt")
            if web and web.upper() not in ("N/A", "NONE") and not inst.get("website"):
                if not web.startswith("http"):
                    web = f"https://{web.lower()}"
                inst["website"] = web

        # 2) Highest-Paid Independent Contractors (990 Part VII Sec B + 990-PF Part VIII)
        inv_fees_total = 0.0
        yr_ocio: Optional[str] = None
        yr_cons: Optional[str] = None
        yr_mgrs: List[str] = []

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

                if role == "ocio" and not yr_ocio:
                    yr_ocio = canon
                elif role == "consultant" and not yr_cons:
                    yr_cons = canon
                if role != "custodian" and canon not in yr_mgrs:
                    yr_mgrs.append(canon)

                if is_latest:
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

            # 3) Officers / Key Employees (latest only)
            elif is_latest and tag in ("Form990PartVIISectionAGrp", "OfficerDirTrstKeyEmplGrp"):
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

            # 4) Form 990 Schedule D Part V — ALL 5 YEARS OF ENDOWMENT HISTORY!
            elif is_latest and tag in (
                "CYEndwmtFundGrp",
                "CYMinus1YrEndwmtFundGrp",
                "CYMinus2YrEndwmtFundGrp",
                "CYMinus3YrEndwmtFundGrp",
                "CYMinus4YrEndwmtFundGrp",
            ):
                offset_map = {
                    "CYEndwmtFundGrp": 0,
                    "CYMinus1YrEndwmtFundGrp": 1,
                    "CYMinus2YrEndwmtFundGrp": 2,
                    "CYMinus3YrEndwmtFundGrp": 3,
                    "CYMinus4YrEndwmtFundGrp": 4,
                }
                yr_offset = offset_map[tag]
                endw_yr = (tax_yr - yr_offset) if tax_yr else None
                beg = _safe_float(_find_text(el, "BeginningYearBalanceAmt"))
                end = _safe_float(_find_text(el, "EndYearBalanceAmt"))
                inv_earn = _safe_float(_find_text(el, "InvestmentEarningsOrLossesAmt"))
                grants = _safe_float(_find_text(el, "GrantsOrScholarshipsAmt")) or 0.0
                other_exp = _safe_float(_find_text(el, "OtherExpendituresAmt")) or 0.0
                admin_exp = _safe_float(_find_text(el, "AdministrativeExpensesAmt")) or 0.0

                ret_pct = round((inv_earn / beg) * 100.0, 2) if (inv_earn is not None and beg and beg > 0) else None
                sp_pct = round(((grants + other_exp) / beg) * 100.0, 2) if (beg and beg > 0 and (grants + other_exp) > 0) else None
                fee_bps_yr = round((admin_exp / beg) * 10000.0, 1) if (admin_exp > 0 and beg and beg > 0) else None

                if endw_yr:
                    _merge_history_year(
                        profile.historical_filings,
                        endw_yr,
                        {
                            "aum_usd": end,
                            "return_pct": ret_pct,
                            "return_basis": "endowment_total_return",
                            "spending_rate_pct": sp_pct,
                            "fee_usd": admin_exp if admin_exp > 0 else None,
                            "fee_bps": fee_bps_yr,
                            "source": f"Form 990 Sch. D ({endw_yr})",
                        },
                    )

                if yr_offset == 0:
                    if sp_pct is not None:
                        profile.spending_rate_pct = sp_pct
                    if ret_pct is not None and profile.return_1yr_pct is None:
                        profile.return_1yr_pct = ret_pct
                    if admin_exp > 0 and (profile.total_fees_usd is None or admin_exp > profile.total_fees_usd):
                        profile.total_fees_usd = admin_exp
                    if end and end > 0:
                        profile.citations.append({
                            "field": "endowment_balance",
                            "value": f"${end:,.0f} (5-yr Schedule D series extracted)",
                            "source": f"IRS Form 990 Schedule D Part V ({tax_yr})",
                            "url": xml_url,
                            "confidence": 0.98,
                        })

        # 5) Balance sheet & fee extraction
        yr_fee_usd = inv_fees_total if inv_fees_total > 0 else None
        yr_aum = _safe_float(_find_text(root, "FMVAssetsEOYAmt", "TotalAssetsEOYAmt"))

        if is_990pf:
            pf_inv_fees = _safe_float(_find_text(root, "OtherProfFeesNetInvstIncmAmt"))
            if pf_inv_fees and pf_inv_fees > 0:
                yr_fee_usd = pf_inv_fees
            if is_latest:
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

                if yr_fee_usd and yr_fee_usd > 0:
                    profile.total_fees_usd = yr_fee_usd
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
                yr_fee_usd = inv_mgmt_fee
            if is_latest:
                if yr_fee_usd and yr_fee_usd > 0:
                    profile.total_fees_usd = yr_fee_usd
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

        # Record this filing year's provider & fee snapshot into historical_filings
        if tax_yr:
            denom = yr_aum or inst.get("aum_usd") or 0.0
            yr_bps = round((yr_fee_usd / denom) * 10000.0, 1) if (yr_fee_usd and denom > 0) else None
            _merge_history_year(
                profile.historical_filings,
                tax_yr,
                {
                    "aum_usd": yr_aum,
                    "fee_usd": yr_fee_usd,
                    "fee_bps": yr_bps,
                    "ocio": yr_ocio,
                    "consultant": yr_cons,
                    "managers": yr_mgrs,
                    "source": f"{form_label} ({tax_yr})",
                },
            )

        if is_latest:
            aum = inst.get("aum_usd") or 0.0
            if profile.total_fees_usd and aum > 0:
                profile.estimated_fee_bps = round((profile.total_fees_usd / aum) * 10000.0, 1)

    def _extract_ef_institution(
        self,
        inst: Dict[str, Any],
        profile: IntelProfileRecord,
        contacts: List[ContactRecord],
        download_990_xml: bool = True,
        history_years: int = 3,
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
                        "value": f"Assets ${tot_assets:,.0f}, InvInc ${inv_inc:,.0f} ({min(len(filings), 6)} historical years)",
                        "source": f"ProPublica Nonprofit Explorer (FY{f0.get('tax_prd_yr')})",
                        "url": f"https://projects.propublica.org/nonprofits/organizations/{ein}",
                        "confidence": 0.95,
                    })
                # Populate multi-year ProPublica asset history (up to 6 yrs; note Form 990
                # invstmntinc excludes unrealized gains and totassetsend includes operating
                # property for hospitals, so we store realized_yield_pct separately rather
                # than mislabelling it as total endowment return_pct).
                for frow in filings[:6]:
                    yr = _safe_int(frow.get("tax_prd_yr"))
                    a = _safe_float(frow.get("totassetsend"))
                    ii = _safe_float(frow.get("invstmntinc")) or 0.0
                    ng = _safe_float(frow.get("netgnls")) or 0.0
                    if yr and a and a > 0:
                        realized_yld = round(((ii + ng) / a) * 100.0, 2) if (ii != 0 or ng != 0) else None
                        _merge_history_year(
                            profile.historical_filings,
                            yr,
                            {
                                "aum_usd": a,
                                "realized_yield_pct": realized_yld if (realized_yld is not None and -40 < realized_yld < 60) else None,
                                "source": f"ProPublica 990 (FY{yr})",
                            },
                        )

        if download_990_xml:
            xml_list = self._fetch_irs_990_xml_history(ein, max_years=history_years)
            for idx_x, (xml_bytes, _yr, xml_url) in enumerate(xml_list):
                self._parse_990_xml(inst, xml_bytes, xml_url, profile, contacts, is_latest=(idx_x == 0))

    # ── 2. Public DB Pensions: 10-Year Public Plans Data Full Profile ────────

    def _load_ppd_10yr_cache(self) -> Dict[str, List[Dict[str, Any]]]:
        """Lazy-fetch 10-year PPD history (FY2016-FY2025) once per batch if raw_meta lacks ppd_history."""
        if self._ppd_bulk_cache is not None:
            return self._ppd_bulk_cache
        url = "https://publicplansdata.org/api/"
        params = {
            "q": "QVariables",
            "variables": "PlanName,fy,MktAssets_net,ActFundedRatio_GASB,InvestmentReturn_1yr,InvestmentReturnAssumption_GASB,InvestmentConsultantName,EQTotal_Fee,FITotal_Fee,PETotal_Fee,AltMiscTotal_Fee,CashTotal_Fee",
            "filterfystart": "2016",
            "filterfyend": "2025",
            "format": "json",
        }
        cache: Dict[str, Dict[int, Dict[str, Any]]] = {}
        try:
            resp = self.http.get(url, params=params, timeout=60)
            if resp.status_code == 200:
                payload = resp.json()
                for r in (payload[1:] if isinstance(payload, list) and len(payload) > 1 else []):
                    pk = (r.get("PlanName") or "").strip()
                    fy = _safe_int(r.get("fy"))
                    if not pk or not fy:
                        continue
                    snap = cache.setdefault(pk, {}).setdefault(fy, {"year": fy, "source": f"PPD FY{fy}"})
                    mk = _safe_float(r.get("MktAssets_net"))
                    if mk is not None:
                        snap["aum_usd"] = round(mk * 1000.0, 2)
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
                    fp = [_safe_float(r.get(k)) for k in ("EQTotal_Fee", "FITotal_Fee", "PETotal_Fee", "AltMiscTotal_Fee", "CashTotal_Fee")]
                    fv = [x for x in fp if x is not None and x > 0]
                    if fv and mk and mk > 0:
                        tf = sum(fv) * 1000.0
                        snap["fee_usd"] = round(tf, 2)
                        snap["fee_bps"] = round(tf / (mk * 1000.0) * 10000.0, 1)
        except Exception:
            pass
        self._ppd_bulk_cache = {pk: [v for _, v in sorted(yr_map.items()) if len(v) > 2] for pk, yr_map in cache.items()}
        return self._ppd_bulk_cache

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

        # Materialize 10-year PPD history (FY2016-FY2025) for consultant tenure, switches & return tracking
        ppd_hist = meta.get("ppd_history")
        if not ppd_hist and inst.get("ppd_id"):
            ppd_hist = self._load_ppd_10yr_cache().get(inst["ppd_id"], [])
        for h in (ppd_hist or []):
            yr = _safe_int(h.get("year"))
            if not yr:
                continue
            cons_c = None
            raw_c = h.get("consultant_raw") or h.get("consultant")
            if raw_c:
                m = match_known_firms(raw_c)
                cons_c = m[0] if m else clean_org_name(raw_c)
            _merge_history_year(
                profile.historical_filings,
                yr,
                {
                    "aum_usd": h.get("aum_usd"),
                    "funded_ratio_pct": h.get("funded_ratio_pct"),
                    "return_pct": h.get("return_pct"),
                    "discount_rate_pct": h.get("discount_rate_pct"),
                    "consultant": cons_c,
                    "fee_usd": h.get("fee_usd"),
                    "fee_bps": h.get("fee_bps"),
                    "source": h.get("source") or f"PPD FY{yr}",
                },
            )

    # ── 3. Private DB Pensions: Multi-Year DOL 5500 (2022-2025) + SEC 10-K ───

    def _download_dol_file(self, stem: str, year: int = 2025, fallback_prev: bool = True) -> Optional[Path]:
        years_to_try = (year, year - 1) if fallback_prev else (year,)
        for yr in years_to_try:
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

    def _load_dol_sch_c(
        self, year: int = 2025, target_acks: Optional[Set[str]] = None, fallback_prev: bool = True
    ) -> Dict[str, List[Dict[str, Any]]]:
        if year in self._dol_sch_c_cache and target_acks is None:
            return self._dol_sch_c_cache[year]

        codes_by_ack_row: Dict[Tuple[str, str], Set[str]] = {}
        codes_zip = self._download_dol_file("F_SCH_C_PART1_ITEM2_CODES", year=year, fallback_prev=fallback_prev)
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

        zip_path = self._download_dol_file("F_SCH_C_PART1_ITEM2", year=year, fallback_prev=fallback_prev)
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

    def _load_dol_multi_year_history(
        self,
        ein_pn_keys: Set[Tuple[str, str]],
        years: Tuple[int, ...] = (2025, 2024, 2023, 2022),
    ) -> Dict[Tuple[str, str], List[Dict[str, Any]]]:
        """
        Thorough multi-year DOL Form 5500 sweep across 2022-2025 for target `(EIN, PLAN_NUM)` plans:
        extracts yearly AUM, annual net investment return %, funded ratio %, Schedule C fees &
        investment provider rosters to detect exact provider churn & incumbent tenure.
        """
        history_by_plan: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        if not ein_pn_keys:
            return history_by_plan

        for yr in years:
            f5500_zip = self._download_dol_file("F_5500", year=yr, fallback_prev=False)
            if not f5500_zip:
                continue

            # 1) Map target (EIN, PN) -> ACK_ID for this filing year
            ack_to_key: Dict[str, Tuple[str, str]] = {}
            with zipfile.ZipFile(f5500_zip, "r") as zf:
                csvs = [n for n in zf.namelist() if n.lower().endswith(".csv")]
                if csvs:
                    with zf.open(csvs[0], "r") as raw_f:
                        for row in csv.DictReader(io.TextIOWrapper(raw_f, encoding="utf-8", errors="replace", newline="")):
                            ein = (row.get("SPONS_DFE_EIN") or "").strip().zfill(9)
                            pn = (row.get("SPONS_DFE_PN") or "").strip().zfill(3)
                            key = (ein, pn)
                            if key in ein_pn_keys and row.get("ACK_ID"):
                                ack_to_key[row["ACK_ID"]] = key
            if not ack_to_key:
                continue
            target_acks = set(ack_to_key.keys())

            # 2) Schedule H: BOY/EOY assets, net investment income (for exact annual return %), admin/inv fees
            sch_h_stats: Dict[str, Dict[str, Any]] = {}
            sch_h_zip = self._download_dol_file("F_SCH_H", year=yr, fallback_prev=False)
            if sch_h_zip:
                with zipfile.ZipFile(sch_h_zip, "r") as zf:
                    csvs = [n for n in zf.namelist() if n.lower().endswith(".csv")]
                    if csvs:
                        with zf.open(csvs[0], "r") as raw_f:
                            for row in csv.DictReader(io.TextIOWrapper(raw_f, encoding="utf-8", errors="replace", newline="")):
                                ack = row.get("ACK_ID")
                                if ack not in target_acks:
                                    continue
                                boy = _safe_float(row.get("TOT_ASSETS_BOY_AMT"))
                                eoy = _safe_float(row.get("TOT_ASSETS_EOY_AMT"))
                                # Net investment income = total income minus employer/participant contributions
                                tot_inc = _safe_float(row.get("TOT_INCOME_AMT"))
                                contrib = _safe_float(row.get("TOT_CONTRIB_AMT")) or 0.0
                                net_inv = (tot_inc - contrib) if tot_inc is not None else None
                                avg_aum = ((boy + eoy) / 2.0) if (boy and eoy) else (boy or eoy)
                                ret_pct = round((net_inv / avg_aum) * 100.0, 2) if (net_inv is not None and avg_aum and avg_aum > 0) else None
                                if ret_pct is not None and not (-55.0 < ret_pct < 75.0):
                                    ret_pct = None
                                sch_h_stats[ack] = {
                                    "aum_usd": eoy,
                                    "return_pct": ret_pct,
                                    "inv_mgmt_fees": _safe_float(row.get("ADMIN_SRVC_INVST_MGMT_AMT")),
                                }

            # 3) Schedule SB: actuarial funded ratio & effective interest rate
            sch_sb_stats: Dict[str, Dict[str, Any]] = {}
            sch_sb_zip = self._download_dol_file("F_SCH_SB", year=yr, fallback_prev=False)
            if sch_sb_zip:
                with zipfile.ZipFile(sch_sb_zip, "r") as zf:
                    csvs = [n for n in zf.namelist() if n.lower().endswith(".csv")]
                    if csvs:
                        with zf.open(csvs[0], "r") as raw_f:
                            for row in csv.DictReader(io.TextIOWrapper(raw_f, encoding="utf-8", errors="replace", newline="")):
                                ack = row.get("ACK_ID")
                                if ack not in target_acks:
                                    continue
                                fp = _safe_float(row.get("SB_FNDNG_TRGT_ATTNMT_PCT"))
                                if fp is None:
                                    mv = _safe_float(row.get("SB_CURR_MKT_VAL_ASSETS_AMT"))
                                    ft = _safe_float(row.get("SB_TOT_FNDNG_TRGT_AMT"))
                                    fp = round(mv / ft * 100.0, 2) if (mv and ft and ft > 0) else None
                                sch_sb_stats[ack] = {
                                    "funded_ratio_pct": round(fp, 2) if fp is not None else None,
                                    "discount_rate_pct": _safe_float(row.get("SB_EFF_INT_RATE_PRCNT")),
                                }

            # 4) Schedule C + Federal Service Codes: yearly OCIO / consultant / manager roster & fees
            sch_c_yr = self._load_dol_sch_c(year=yr, target_acks=target_acks, fallback_prev=False)

            for ack, key in ack_to_key.items():
                h_s = sch_h_stats.get(ack, {})
                sb_s = sch_sb_stats.get(ack, {})
                provs = sorted(sch_c_yr.get(ack) or [], key=lambda x: -(x.get("total_comp") or 0.0))

                classified: List[Tuple[str, str, Dict[str, Any], Set[str]]] = []
                total_c_fees = 0.0
                for p in provs[:30]:
                    codes = set(p.get("service_codes") or [])
                    role, canon = _classify_provider(p["name"], p.get("rel", ""), dol_codes=codes)
                    if role == "other":
                        continue
                    comp = p.get("total_comp") or 0.0
                    total_c_fees += comp
                    classified.append((role, canon, p, codes))

                non_cust = [c for c in classified if c[0] != "custodian"]
                has_cons = any(c[0] == "consultant" for c in non_cust)
                is_mm = len(non_cust) >= 5

                yr_ocio = None
                yr_cons = None
                yr_mgrs: List[str] = []
                for role, canon, p, _codes in classified:
                    comp = p.get("total_comp") or 0.0
                    rel_low = (p.get("rel") or "").lower()
                    explicit_ocio = any(k in rel_low for k in ("ocio", "outsourced", "discretionary"))
                    fee_share = (comp / total_c_fees) if total_c_fees > 0 else 0.0
                    eff_role = role
                    if role == "ocio" and is_mm and not explicit_ocio and (has_cons or fee_share < 0.50):
                        eff_role = "manager"
                    if eff_role == "ocio" and not yr_ocio:
                        yr_ocio = canon
                    elif eff_role == "consultant" and not yr_cons:
                        yr_cons = canon
                    if eff_role != "custodian" and canon not in yr_mgrs:
                        yr_mgrs.append(canon)

                aum = h_s.get("aum_usd")
                fee_usd = total_c_fees if total_c_fees > 0 else h_s.get("inv_mgmt_fees")
                fee_bps = round(fee_usd / aum * 10000.0, 1) if (fee_usd and aum and aum > 0) else None

                history_by_plan.setdefault(key, []).append({
                    "year": yr,
                    "aum_usd": aum,
                    "return_pct": h_s.get("return_pct"),
                    "funded_ratio_pct": sb_s.get("funded_ratio_pct"),
                    "discount_rate_pct": sb_s.get("discount_rate_pct"),
                    "fee_usd": round(fee_usd, 2) if fee_usd else None,
                    "fee_bps": fee_bps,
                    "ocio": yr_ocio,
                    "consultant": yr_cons,
                    "managers": yr_mgrs,
                    "source": f"DOL Form 5500 ({yr})",
                })

        return history_by_plan

    def _fetch_sec_10k_footnote_history(
        self, cik: str, keywords: Tuple[str, ...], max_filings: int = 3
    ) -> List[Tuple[int, str, str]]:
        """
        Fetch up to `max_filings` recent annual 10-K primary HTMLs from SEC EDGAR and
        extract clean footnote windows for each year: [(filing_year, text, doc_url), ...].
        """
        cik_pad = cik.zfill(10)
        sub_url = f"https://data.sec.gov/submissions/CIK{cik_pad}.json"
        out: List[Tuple[int, str, str]] = []
        try:
            r = self.http.get(sub_url, timeout=20)
            if r.status_code != 200:
                return out
            recent = (r.json().get("filings") or {}).get("recent") or {}
            forms = recent.get("form") or []
            accns = recent.get("accessionNumber") or []
            docs = recent.get("primaryDocument") or []
            rdates = recent.get("reportDate") or recent.get("filingDate") or []

            targets: List[Tuple[int, str]] = []
            for form, accn, doc, rdt in zip(forms, accns, docs, rdates):
                if form == "10-K" and accn and doc:
                    yr = int(rdt[:4]) if rdt and len(rdt) >= 4 and rdt[:4].isdigit() else 0
                    doc_url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accn.replace('-', '')}/{doc}"
                    targets.append((yr, doc_url))
                    if len(targets) >= max_filings:
                        break

            for yr, doc_url in targets:
                r_doc = self.http.get(doc_url, timeout=30)
                if r_doc.status_code != 200:
                    continue
                text = re.sub(r"<[^>]+>", " ", r_doc.text)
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
                if windows:
                    out.append((yr, "\n...\n".join(windows), doc_url))
        except Exception:
            pass
        return out

    def _fetch_sec_10k_footnote_text(self, cik: str, keywords: Tuple[str, ...]) -> Tuple[Optional[str], Optional[str]]:
        res = self._fetch_sec_10k_footnote_history(cik, keywords, max_filings=1)
        return (res[0][1], res[0][2]) if res else (None, None)

    def _extract_private_db(
        self,
        inst: Dict[str, Any],
        profile: IntelProfileRecord,
        sch_c_map: Optional[Dict[str, List[Dict[str, Any]]]] = None,
        dol_history_map: Optional[Dict[Tuple[str, str], List[Dict[str, Any]]]] = None,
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

        # Merge multi-year DOL Form 5500 history (2022-2025) by (EIN, PLAN_NUM)
        if dol_history_map and inst.get("ein") and inst.get("dol_plan_num"):
            plan_key = (str(inst["ein"]).zfill(9), str(inst["dol_plan_num"]).zfill(3))
            for hrow in dol_history_map.get(plan_key, []):
                yr = _safe_int(hrow.get("year"))
                if yr:
                    _merge_history_year(profile.historical_filings, yr, hrow)
            hist_rets = [h["return_pct"] for h in profile.historical_filings if h.get("return_pct") is not None]
            if hist_rets and profile.return_1yr_pct is None:
                profile.return_1yr_pct = hist_rets[-1]

        cik = inst.get("cik")
        if cik:
            self._extract_sec_db_facts(cik, profile, parse_10k_footnotes=parse_10k_footnotes)

    def _extract_sec_db_facts(self, cik: str, profile: IntelProfileRecord, parse_10k_footnotes: bool = True) -> None:
        url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik.zfill(10)}.json"
        resp = self.http.get(url, timeout=25)
        if resp.status_code == 200:
            us_gaap = (resp.json().get("facts") or {}).get("us-gaap") or {}

            def _annual_series(tag: str, unit: str = "USD", max_yrs: int = 6) -> Dict[int, float]:
                items = ((us_gaap.get(tag) or {}).get("units") or {}).get(unit) or []
                ten_k = [x for x in items if x.get("form") in ("10-K", "10-K/A")] or items
                by_yr: Dict[int, Tuple[str, float]] = {}
                for x in ten_k:
                    end = x.get("end") or ""
                    filed = x.get("filed") or ""
                    v = _safe_float(x.get("val"))
                    if v is None or len(end) < 4 or not end[:4].isdigit():
                        continue
                    # For duration tags (returns), skip quarterly snippets (<280 days)
                    st = x.get("start")
                    if st and len(st) >= 10 and len(end) >= 10:
                        try:
                            if int(end[:4]) == int(st[:4]) and int(end[5:7]) - int(st[5:7]) < 9:
                                continue
                        except Exception:
                            pass
                    yr = int(end[:4])
                    if yr not in by_yr or filed > by_yr[yr][0]:
                        by_yr[yr] = (filed, v)
                sorted_yrs = sorted(by_yr.keys(), reverse=True)[:max_yrs]
                return {y: by_yr[y][1] for y in sorted_yrs}

            fv_s = _annual_series("DefinedBenefitPlanFairValueOfPlanAssets", "USD")
            pbo_s = _annual_series("DefinedBenefitPlanBenefitObligation", "USD")
            act_ret_s = _annual_series("DefinedBenefitPlanActualReturnOnPlanAssets", "USD")
            disc_s = _annual_series("DefinedBenefitPlanAssumptionsUsedCalculatingBenefitObligationDiscountRate", "pure")
            eroa_s = _annual_series("DefinedBenefitPlanAssumptionsUsedCalculatingNetPeriodicBenefitCostExpectedLongTermReturnOnAssets", "pure")

            all_yrs = sorted(set(fv_s) | set(pbo_s) | set(act_ret_s))
            for yr in all_yrs:
                fv_v = fv_s.get(yr)
                pbo_v = pbo_s.get(yr)
                fnd_v = round((fv_v / pbo_v) * 100.0, 2) if (fv_v and pbo_v and pbo_v > 0) else None
                prev_fv = fv_s.get(yr - 1) or fv_v
                ret_usd = act_ret_s.get(yr)
                ret_pct = round((ret_usd / prev_fv) * 100.0, 2) if (ret_usd is not None and prev_fv and prev_fv > 0) else None
                if ret_pct is not None and not (-55.0 < ret_pct < 75.0):
                    ret_pct = None
                disc_v = disc_s.get(yr)
                disc_pct = round(disc_v * 100.0 if disc_v < 1 else disc_v, 2) if disc_v is not None else None
                _merge_history_year(
                    profile.historical_filings,
                    yr,
                    {
                        "aum_usd": fv_v,
                        "funded_ratio_pct": fnd_v,
                        "return_pct": ret_pct,
                        "discount_rate_pct": disc_pct,
                        "source": f"SEC 10-K XBRL ({yr})",
                    },
                )

            if fv_s and pbo_s:
                latest_yr = max(set(fv_s) & set(pbo_s)) if (set(fv_s) & set(pbo_s)) else None
                if latest_yr and pbo_s[latest_yr] > 0 and profile.funded_ratio_pct is None:
                    profile.funded_ratio_pct = round((fv_s[latest_yr] / pbo_s[latest_yr]) * 100.0, 2)
                    profile.citations.append({
                        "field": "funded_ratio",
                        "value": f"{profile.funded_ratio_pct}% ({len(all_yrs)}-yr 10-K XBRL series)",
                        "source": f"SEC 10-K XBRL ({latest_yr})",
                        "url": f"https://www.sec.gov/edgar/browse/?CIK={cik}",
                        "confidence": 0.98,
                    })
            if disc_s and profile.discount_rate_pct is None:
                d0 = disc_s[max(disc_s)]
                profile.discount_rate_pct = round(d0 * 100.0 if d0 < 1 else d0, 2)
            if eroa_s and profile.eroa_pct is None:
                e0 = eroa_s[max(eroa_s)]
                profile.eroa_pct = round(e0 * 100.0 if e0 < 1 else e0, 2)

        if parse_10k_footnotes:
            alloc = profile.asset_allocation or {}
            needs_lookthrough = (not alloc) or (alloc.get("pooled_funds_master_trust", 0) >= 60.0)
            fn_hist = self._fetch_sec_10k_footnote_history(
                cik, ("target allocation", "plan assets", "defined benefit pension"), max_filings=3
            )
            for idx_f, (f_yr, fn_text, doc_url) in enumerate(fn_hist):
                if idx_f == 0 and needs_lookthrough:
                    parsed_alloc = extract_allocation_from_prose(fn_text)
                    if parsed_alloc:
                        profile.asset_allocation = parsed_alloc
                        profile.allocation_as_of = str(f_yr or "10-K")
                        profile.citations.append({
                            "field": "asset_allocation_10k_lookthrough",
                            "value": str(parsed_alloc),
                            "source": f"SEC 10-K Pension Footnote ({f_yr})",
                            "url": doc_url,
                            "confidence": 0.88,
                        })
                firms = match_known_firms(fn_text)
                if f_yr and firms:
                    _merge_history_year(profile.historical_filings, f_yr, {"managers": firms, "source": f"SEC 10-K ({f_yr})"})
                if idx_f == 0:
                    for firm in firms:
                        if not any(m.get("name") == firm for m in profile.incumbent_managers):
                            profile.incumbent_managers.append({
                                "name": firm,
                                "raw_name": firm,
                                "role": "manager",
                                "service_desc": f"Disclosed in SEC 10-K Pension Footnote ({f_yr})",
                                "fee_usd": None,
                                "source": f"SEC 10-K ({f_yr})",
                            })

    # ── 4. Insurance Companies: 5-Year SEC 10-K Facts + Multi-Year 10-Ks / 990 ─

    def _extract_insurance(
        self,
        inst: Dict[str, Any],
        profile: IntelProfileRecord,
        contacts: List[ContactRecord],
        download_990_xml: bool = True,
        parse_10k_footnotes: bool = True,
        history_years: int = 3,
    ) -> None:
        if inst.get("ein") and not inst.get("cik"):
            self._extract_ef_institution(inst, profile, contacts, download_990_xml=download_990_xml, history_years=history_years)
            return

        cik = inst.get("cik")
        if not cik:
            return
        url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik.zfill(10)}.json"
        resp = self.http.get(url, timeout=25)
        if resp.status_code == 200:
            us_gaap = (resp.json().get("facts") or {}).get("us-gaap") or {}

            def _annual_usd(*tags: str, max_yrs: int = 6) -> Dict[int, float]:
                for t in tags:
                    items = ((us_gaap.get(t) or {}).get("units") or {}).get("USD") or []
                    if not items:
                        continue
                    ten_k = [x for x in items if x.get("form") in ("10-K", "10-K/A")] or items
                    by_yr: Dict[int, Tuple[str, float]] = {}
                    for x in ten_k:
                        end = x.get("end") or ""
                        filed = x.get("filed") or ""
                        v = _safe_float(x.get("val"))
                        if v is None or v <= 0 or len(end) < 4 or not end[:4].isdigit():
                            continue
                        st = x.get("start")
                        if st and len(st) >= 10 and len(end) >= 10:
                            try:
                                if int(end[:4]) == int(st[:4]) and int(end[5:7]) - int(st[5:7]) < 9:
                                    continue
                            except Exception:
                                pass
                        yr = int(end[:4])
                        if yr not in by_yr or filed > by_yr[yr][0]:
                            by_yr[yr] = (filed, v)
                    if by_yr:
                        yrs = sorted(by_yr.keys(), reverse=True)[:max_yrs]
                        return {y: by_yr[y][1] for y in yrs}
                return {}

            fm_s = _annual_usd("AvailableForSaleSecuritiesDebtSecurities", "MarketableSecuritiesFixedMaturities", "DebtSecuritiesAvailableForSaleExcludingAccruedInterest")
            eq_s = _annual_usd("EquitySecuritiesFvNi", "MarketableEquitySecurities", "EquitySecuritiesWithoutReadilyDeterminableFairValueAmount")
            st_s = _annual_usd("ShortTermInvestments", "CashAndCashEquivalentsAtCarryingValue")
            oth_s = _annual_usd("OtherInvestments", "OtherLongTermInvestments")
            nii_s = _annual_usd("NetInvestmentIncome", "InvestmentIncomeNet")
            tot_s = _annual_usd("Investments")

            all_yrs = sorted(set(tot_s) | set(fm_s) | set(nii_s))
            for yr in all_yrs:
                base_tot = (fm_s.get(yr) or 0.0) + (eq_s.get(yr) or 0.0) + (st_s.get(yr) or 0.0) + (oth_s.get(yr) or 0.0)
                aum_yr = tot_s.get(yr) or (base_tot if base_tot > 0 else None)
                nii_yr = nii_s.get(yr)
                yld_yr = round((nii_yr / aum_yr) * 100.0, 2) if (nii_yr and aum_yr and aum_yr > 0) else None
                _merge_history_year(
                    profile.historical_filings,
                    yr,
                    {
                        "aum_usd": aum_yr,
                        "net_inv_yield_pct": yld_yr,
                        "return_pct": yld_yr,
                        "source": f"SEC 10-K XBRL ({yr})",
                    },
                )

            if all_yrs:
                ly = all_yrs[-1]
                base_total = (fm_s.get(ly) or 0.0) + (eq_s.get(ly) or 0.0) + (st_s.get(ly) or 0.0) + (oth_s.get(ly) or 0.0)
                if base_total > 0:
                    alloc = {
                        "fixed_income": round((fm_s.get(ly) or 0.0) / base_total * 100.0, 1),
                        "public_equity": round((eq_s.get(ly) or 0.0) / base_total * 100.0, 1),
                        "private_equity_alts": round((oth_s.get(ly) or 0.0) / base_total * 100.0, 1),
                        "cash_other": round((st_s.get(ly) or 0.0) / base_total * 100.0, 1),
                    }
                    profile.asset_allocation = {k: v for k, v in alloc.items() if v > 0}
                    profile.allocation_as_of = str(ly)

                denom = tot_s.get(ly) or base_total or inst.get("aum_usd") or 0.0
                if nii_s.get(ly) and denom > 0:
                    profile.net_inv_yield_pct = round((nii_s[ly] / denom) * 100.0, 2)
                    profile.citations.append({
                        "field": "general_account_yield",
                        "value": f"Net Investment Yield {profile.net_inv_yield_pct}% ({len(all_yrs)}-yr 10-K XBRL series)",
                        "source": f"SEC 10-K XBRL ({ly})",
                        "url": f"https://www.sec.gov/edgar/browse/?CIK={cik}",
                        "confidence": 0.95,
                    })

        if parse_10k_footnotes:
            fn_hist = self._fetch_sec_10k_footnote_history(
                cik, ("investment manager", "external investment", "asset manager", "investment advisory"), max_filings=3
            )
            for idx_f, (f_yr, fn_text, doc_url) in enumerate(fn_hist):
                firms = match_known_firms(fn_text)
                if f_yr and firms:
                    _merge_history_year(profile.historical_filings, f_yr, {"managers": firms, "source": f"SEC 10-K ({f_yr})"})
                if idx_f == 0:
                    for firm in firms:
                        if not profile.current_ocio:
                            profile.current_ocio = firm
                            profile.ocio_source = f"SEC 10-K Investments Disclosure ({f_yr})"
                        if not any(m.get("name") == firm for m in profile.incumbent_managers):
                            profile.incumbent_managers.append({
                                "name": firm,
                                "raw_name": firm,
                                "role": "manager",
                                "service_desc": f"Disclosed in SEC 10-K Investments section ({f_yr})",
                                "fee_usd": None,
                                "source": f"SEC 10-K ({f_yr})",
                            })
                            profile.citations.append({
                                "field": "external_insurance_manager",
                                "value": firm,
                                "source": f"SEC 10-K Investments Disclosure ({f_yr})",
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
        deep_history: bool = True,
    ) -> Dict[str, Any]:
        if institution_ids:
            insts = [x for iid in institution_ids if (x := self.store.get_institution(iid))]
        else:
            insts, _ = self.store.list_institutions(segment=segment, sort_by="aum_desc", limit=limit)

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
                    dol_history_map = self._load_dol_multi_year_history(ein_pn_keys, years=(2025, 2024, 2023, 2022))

        processed = 0
        profiles_written = 0
        contacts_written = 0
        xml_hist_years = 3 if deep_history else 1

        for inst in insts:
            processed += 1
            try:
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
                    historical_filings=list(existing.get("historical_filings") or []),
                    insights=list(existing.get("insights") or []),
                    peer_benchmarks=dict(existing.get("peer_benchmarks") or {}),
                )
                contacts: List[ContactRecord] = []

                seg = inst.get("segment")
                if seg == "endowment_foundation":
                    self._extract_ef_institution(inst, profile, contacts, download_990_xml=download_990_xml, history_years=xml_hist_years)
                elif seg == "public_db":
                    self._extract_public_db(inst, profile)
                elif seg == "private_db":
                    self._extract_private_db(inst, profile, sch_c_map=sch_c_map, dol_history_map=dol_history_map, parse_10k_footnotes=parse_10k_footnotes)
                elif seg == "insurance":
                    self._extract_insurance(inst, profile, contacts, download_990_xml=download_990_xml, parse_10k_footnotes=parse_10k_footnotes, history_years=xml_hist_years)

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
            except Exception:
                # Isolate per-institution transient failures so long multi-year batches complete cleanly
                continue

        return {
            "processed": processed,
            "upserted": profiles_written,
            "contacts_upserted": contacts_written,
        }
