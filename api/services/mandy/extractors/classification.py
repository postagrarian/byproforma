from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Set, Tuple

from services.mandy.models import (
    KNOWN_CUSTODIANS,
    NON_INVESTMENT_VENDOR_BLOCKLIST,
    PRIMARY_CONSULTANTS,
    SINGLE_SLEEVE_MANAGERS,
    match_known_firms,
)
from services.mandy.utils import clean_org_name

DOL_ADVISORY_CODES = {"26", "27"}
DOL_MGMT_CODES = {"28", "51", "52"}
DOL_CUSTODY_CODES = {"21", "22", "23", "25"}
DOL_INVESTMENT_CODES = DOL_ADVISORY_CODES | DOL_MGMT_CODES | DOL_CUSTODY_CODES
DOL_NON_INVESTMENT_ONLY_CODES = {
    "10", "11", "12", "13", "14", "15", "16", "17", "18", "19", "20", "29",
    "30", "37", "38", "49", "50", "57", "60", "62", "64", "71",
}


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _find_text(elem: ET.Element, *local_names: str) -> Optional[str]:
    targets = set(local_names)
    for child in elem.iter():
        if _strip_ns(child.tag) in targets and child.text and child.text.strip():
            return child.text.strip()
    return None


def _is_investment_vendor(
    name: str, service_desc: str = "", dol_codes: Optional[Set[str]] = None
) -> bool:
    """Strict gate keeping non-investment contractors out."""
    codes = dol_codes or set()
    if codes:
        if codes & DOL_INVESTMENT_CODES:
            return True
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
    if any(
        bad in svc_low
        for bad in (
            "construct", "audit", "account", "tax ", "legal", "litigation", "staffing",
            "it consult", "technology", "software", "marketing", "fundrais", "printing",
            "billing", "medical", "clinical", "physician", "pharmacy", "insurance broker",
            "actuar",
        )
    ):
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
    """Classify a filing-disclosed vendor into (role, canonical_name)."""
    codes = dol_codes or set()
    if not _is_investment_vendor(name, service_desc, dol_codes=codes):
        return "other", clean_org_name(name)

    combined = f"{name} {service_desc}".strip()
    low = combined.lower()
    matched = match_known_firms(name)
    canon = matched[0] if matched else clean_org_name(name)

    is_custodian_name = any(cust.lower() in name.lower() for cust in KNOWN_CUSTODIANS)
    svc_low = (service_desc or "").lower()
    if (codes & DOL_CUSTODY_CODES) and not (codes & (DOL_ADVISORY_CODES | DOL_MGMT_CODES)):
        for cust in KNOWN_CUSTODIANS:
            if cust.lower() in name.lower():
                return "custodian", cust
        return "custodian", clean_org_name(name)
    if is_custodian_name and (
        any(k in svc_low for k in ("custod", "depository", "directed trustee", "master trust"))
        or (any(k in low for k in ("custod", "trust", "bank", "depository")) and not matched)
    ) and not any(k in svc_low for k in ("ocio", "outsourced", "investment management", "advisory")):
        for cust in KNOWN_CUSTODIANS:
            if cust.lower() in name.lower():
                return "custodian", cust

    if any(k in low for k in ("ocio", "outsourced cio", "outsourced chief investment", "discretionary investment")):
        return "ocio", canon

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
    """Deterministically extract asset-allocation percentages from 10-K/IPS/ACFR prose."""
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
            target[k] = v
    history.sort(key=lambda x: int(x.get("year") or 0))
