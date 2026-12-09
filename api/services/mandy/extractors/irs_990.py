from __future__ import annotations

import csv
import xml.etree.ElementTree as ET
import zipfile
from typing import Any, Dict, List, Optional, Set, Tuple

from services.mandy.base import CACHE_DIR
from services.mandy.extractors.classification import (
    _classify_provider,
    _find_text,
    _merge_history_year,
    _strip_ns,
)
from services.mandy.models import ContactRecord, IntelProfileRecord, classify_contact_role
from services.mandy.utils import clean_org_name, safe_float, safe_int


class IRS990ExtractorMixin:
    """ProPublica + IRS Form 990 / 990-PF XML multi-year extraction."""

    def _load_irs_xml_index_multi(
        self, years: Tuple[int, ...] = (2025, 2024, 2023, 2022)
    ) -> Dict[str, List[Tuple[int, str, str]]]:
        with self._index_lock:
            if self._irs_xml_index_multi is not None:
                return self._irs_xml_index_multi
            idx: Dict[str, List[Tuple[int, str, str]]] = {}
            for yr in years:
                cache_path = CACHE_DIR / f"irs_990_index_{yr}.csv"
                url = f"https://apps.irs.gov/pub/epostcard/990/xml/{yr}/index_{yr}.csv"
                downloaded = self.http.download_to_cache(
                    url, cache_path, timeout=120, chunk_size=1024 * 256
                )
                if not downloaded or not downloaded.exists():
                    continue
                seen_yr: Set[str] = set()
                with downloaded.open("r", encoding="utf-8", errors="replace", newline="") as f:
                    for row in csv.DictReader(f):
                        ein = (row.get("EIN") or "").strip().zfill(9)
                        oid = (row.get("OBJECT_ID") or "").strip()
                        batch = (row.get("XML_BATCH_ID") or "").strip()
                        if ein and oid and batch and ein not in seen_yr:
                            seen_yr.add(ein)
                            idx.setdefault(ein, []).append((yr, batch, oid))
            self._irs_xml_index_multi = idx
            return idx

    def _load_irs_xml_index(
        self, years: Tuple[int, ...] = (2025, 2024)
    ) -> Dict[str, Tuple[int, str, str]]:
        multi = self._load_irs_xml_index_multi(years=years)
        return {ein: entries[0] for ein, entries in multi.items() if entries}

    def _fetch_irs_990_xml_entry(
        self, ein: str, yr: int, batch: str, oid: str
    ) -> Optional[Tuple[bytes, int, str]]:
        xml_cache = CACHE_DIR / "xml_990" / f"{ein}_{yr}_{oid}.xml"
        if xml_cache.exists():
            return (
                xml_cache.read_bytes(),
                yr,
                f"https://apps.irs.gov/pub/epostcard/990/xml/{yr}/{batch}.zip#{oid}_public.xml",
            )

        batch_zip = CACHE_DIR / "xml_batches" / f"{batch}.zip"
        url = f"https://apps.irs.gov/pub/epostcard/990/xml/{yr}/{batch}.zip"
        downloaded = self.http.download_to_cache(url, batch_zip, timeout=180)
        if not downloaded:
            return None

        target_name = f"{oid}_public.xml"
        try:
            with zipfile.ZipFile(downloaded, "r") as zf:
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

    def _fetch_irs_990_xml_history(
        self, ein: str, max_years: int = 3
    ) -> List[Tuple[bytes, int, str]]:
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
        try:
            root = ET.fromstring(xml_bytes)
        except Exception:
            return

        is_990pf = any(_strip_ns(el.tag) == "IRS990PF" for el in root.iter())
        form_label = "IRS Form 990-PF" if is_990pf else "IRS Form 990"
        tax_yr = safe_int(_find_text(root, "TaxYr")) or inst.get("aum_as_of_year")

        if is_latest:
            web = _find_text(root, "WebsiteAddressTxt")
            if web and web.upper() not in ("N/A", "NONE") and not inst.get("website"):
                if not web.startswith("http"):
                    web = f"https://{web.lower()}"
                inst["website"] = web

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
                vendor = _find_text(el, "BusinessNameLine1Txt", "BusinessNameLine1", "PersonNm") or ""
                service = _find_text(el, "ServicesDesc", "ServiceTypeTxt") or ""
                comp = safe_float(_find_text(el, "CompensationAmt"))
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

                    profile.incumbent_managers.append(
                        {
                            "name": canon,
                            "raw_name": clean_org_name(vendor),
                            "role": role,
                            "service_desc": service,
                            "fee_usd": comp,
                            "source": f"{form_label} ({tax_yr})",
                        }
                    )
                    profile.citations.append(
                        {
                            "field": f"contractor:{role}",
                            "value": f"{canon} (${comp:,.0f})" if comp else canon,
                            "source": f"{form_label} ({tax_yr})",
                            "url": xml_url,
                            "confidence": 0.96,
                        }
                    )

            elif is_latest and tag in ("Form990PartVIISectionAGrp", "OfficerDirTrstKeyEmplGrp"):
                person = _find_text(el, "PersonNm", "PersonFullName") or ""
                title = _find_text(el, "TitleTxt", "Title") or ""
                comp = safe_float(_find_text(el, "ReportableCompFromOrgAmt", "CompensationAmt"))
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
                beg = safe_float(_find_text(el, "BeginningYearBalanceAmt"))
                end = safe_float(_find_text(el, "EndYearBalanceAmt"))
                inv_earn = safe_float(_find_text(el, "InvestmentEarningsOrLossesAmt"))
                grants = safe_float(_find_text(el, "GrantsOrScholarshipsAmt")) or 0.0
                other_exp = safe_float(_find_text(el, "OtherExpendituresAmt")) or 0.0
                admin_exp = safe_float(_find_text(el, "AdministrativeExpensesAmt")) or 0.0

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
                        profile.citations.append(
                            {
                                "field": "endowment_balance",
                                "value": f"${end:,.0f} (5-yr Schedule D series extracted)",
                                "source": f"IRS Form 990 Schedule D Part V ({tax_yr})",
                                "url": xml_url,
                                "confidence": 0.98,
                            }
                        )

        yr_fee_usd = inv_fees_total if inv_fees_total > 0 else None
        yr_aum = safe_float(_find_text(root, "FMVAssetsEOYAmt", "TotalAssetsEOYAmt"))

        if is_990pf:
            pf_inv_fees = safe_float(_find_text(root, "OtherProfFeesNetInvstIncmAmt"))
            if pf_inv_fees and pf_inv_fees > 0:
                yr_fee_usd = pf_inv_fees
            if is_latest:
                bs = next((el for el in root.iter() if _strip_ns(el.tag) == "Form990PFBalanceSheetsGrp"), None)
                if bs is not None:
                    eq = safe_float(_find_text(bs, "CorporateStockEOYFMVAmt", "CorporateStockEOYAmt")) or 0.0
                    gov = safe_float(_find_text(bs, "USAndStateGovtObligEOYFMVAmt", "USAndStateGovtObligEOYAmt")) or 0.0
                    cbond = safe_float(_find_text(bs, "CorporateBondsEOYFMVAmt", "CorporateBondsEOYAmt")) or 0.0
                    fi = gov + cbond
                    re_v = safe_float(_find_text(bs, "InvestmentsLandEOYFMVAmt", "InvestmentsLandBldgEquipEOYAmt")) or 0.0
                    alts = safe_float(_find_text(bs, "InvestmentsOtherEOYFMVAmt", "InvestmentsOtherEOYAmt")) or 0.0
                    cash = (
                        (safe_float(_find_text(bs, "CashEOYFMVAmt", "CashEOYAmt")) or 0.0)
                        + (safe_float(_find_text(bs, "SavingsAndTempCashInvstEOYFMVAmt", "SavingsAndTempCashInvstEOYAmt")) or 0.0)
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
                        profile.citations.append(
                            {
                                "field": "asset_allocation",
                                "value": f"EQ {alloc['public_equity']}%, FI {alloc['fixed_income']}%, Alts {alloc['private_equity_alts']}%, RE {alloc['real_assets']}%, Cash {alloc['cash_other']}%",
                                "source": f"IRS Form 990-PF Part II Balance Sheet ({tax_yr})",
                                "url": xml_url,
                                "confidence": 0.96,
                            }
                        )

                if yr_fee_usd and yr_fee_usd > 0:
                    profile.total_fees_usd = yr_fee_usd
                qual_dist = safe_float(_find_text(root, "QualifyingDistributionsAmt"))
                fmv_nonchar = safe_float(_find_text(root, "FMVAllOtherNoncharitableAstAmt", "NetVlNoncharitableAssetsAmt"))
                if qual_dist and fmv_nonchar and fmv_nonchar > 0:
                    profile.spending_rate_pct = round((qual_dist / fmv_nonchar) * 100.0, 2)
        else:
            inv_mgmt_fee = None
            for el in root.iter():
                if _strip_ns(el.tag) == "FeesForServicesInvstMgmntGrp":
                    inv_mgmt_fee = safe_float(_find_text(el, "TotalAmt"))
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
                        pub_sec = safe_float(_find_text(el, "EOYAmt"))
                    elif tag == "InvestmentsOtherSecuritiesGrp":
                        other_sec = safe_float(_find_text(el, "EOYAmt"))
                    elif tag in ("CashNonInterestBearingGrp", "SavingsAndTempCashInvstGrp"):
                        cash_val += safe_float(_find_text(el, "EOYAmt")) or 0.0

                inv_total = (pub_sec or 0.0) + (other_sec or 0.0) + cash_val
                if inv_total > 0 and not profile.asset_allocation:
                    profile.asset_allocation = {
                        "public_securities_990": round((pub_sec or 0.0) / inv_total * 100.0, 1),
                        "other_alternatives_990": round((other_sec or 0.0) / inv_total * 100.0, 1),
                        "cash_other": round(cash_val / inv_total * 100.0, 1),
                    }
                    profile.allocation_as_of = str(tax_yr)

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
                tot_assets = safe_float(f0.get("totassetsend"))
                if tot_assets and tot_assets > 0:
                    inst["aum_usd"] = tot_assets
                    inst["aum_as_of_year"] = safe_int(f0.get("tax_prd_yr")) or inst.get("aum_as_of_year")
                inv_inc = safe_float(f0.get("invstmntinc"))
                if inv_inc is not None and tot_assets and tot_assets > 0:
                    profile.citations.append(
                        {
                            "field": "propublica_990_summary",
                            "value": f"Assets ${tot_assets:,.0f}, InvInc ${inv_inc:,.0f} ({min(len(filings), 6)} historical years)",
                            "source": f"ProPublica Nonprofit Explorer (FY{f0.get('tax_prd_yr')})",
                            "url": f"https://projects.propublica.org/nonprofits/organizations/{ein}",
                            "confidence": 0.95,
                        }
                    )
                for frow in filings[:6]:
                    yr = safe_int(frow.get("tax_prd_yr"))
                    a = safe_float(frow.get("totassetsend"))
                    ii = safe_float(frow.get("invstmntinc")) or 0.0
                    ng = safe_float(frow.get("netgnls")) or 0.0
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
