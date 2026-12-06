from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional

# ── Universe Bounds (US-only, $250M - $5B) ───────────────────────────────────
MIN_AUM_USD = 250_000_000.0
MAX_AUM_USD = 5_000_000_000.0

SEGMENTS = (
    "endowment_foundation",
    "public_db",
    "private_db",
    "insurance",
)

# ── Curated Institutional OCIO, Consultant & Manager Taxonomies ──────────────
# Used for deterministic matching across Form 990 Part VII, Form 5500 Sch. C,
# PPD filings, 10-Ks, and paywalled/public trade press headlines.

KNOWN_OCIOS: Dict[str, List[str]] = {
    "Mercer": ["mercer investments", "mercer global", "mercer investment", "mercer"],
    "Cambridge Associates": ["cambridge associates"],
    "Russell Investments": ["russell investments", "russell investment"],
    "SEI": ["sei investments", "sei institutional", "sei trust", "sei global"],
    "Goldman Sachs Asset Management": ["goldman sachs asset management", "gsam", "goldman sachs"],
    "BlackRock": ["blackrock institutional", "blackrock financial", "blackrock"],
    "Commonfund": ["commonfund", "common fund"],
    "TIFF Investment Management": ["tiff investment", "tiff advisory", "the investment fund for foundations"],
    "Agility (Perella Weinberg)": ["agility", "perella weinberg partners agility"],
    "Investure": ["investure"],
    "Makena Capital": ["makena capital"],
    "Global Endowment Management": ["global endowment management"],
    "Strategic Investment Group": ["strategic investment group"],
    "HighVista Strategies": ["highvista strategies", "highvista"],
    "Vanguard Institutional Advisory": ["vanguard institutional advisory", "vanguard institutional"],
    "Morgan Stanley (Graystone)": ["graystone consulting", "morgan stanley institutional", "morgan stanley"],
    "J.P. Morgan Asset Management": ["j.p. morgan asset management", "jpmorgan asset management", "jp morgan asset", "j.p. morgan investment management", "jpmorgan investment management", "jp morgan investment management", "j.p. morgan investment", "jpmorgan institutional"],
    "Northern Trust Asset Management": ["northern trust investments", "northern trust asset management", "northern trust"],
    "State Street Global Advisors": ["state street global advisors", "ssga"],
    "Wilshire": ["wilshire advisors", "wilshire associates", "wilshire"],
    "Aon Investments": ["aon investments", "aon hewitt investment", "aon"],
    "WTW (Willis Towers Watson)": ["willis towers watson", "towers watson investment", "wtw"],
    "NEPC": ["nepc", "new england pension consultants"],
    "Callan": ["callan llc", "callan associates", "callan"],
    "Meketa Investment Group": ["meketa investment", "meketa"],
    "Prime Buchholz": ["prime buchholz"],
    "CornerStone Partners": ["cornerstone partners"],
    "Crewcial Partners": ["crewcial partners"],
    "FEG Investment Advisors": ["feg investment", "fund evaluation group"],
    "Hirtle Callaghan": ["hirtle callaghan", "hirtle, callaghan"],
    "Clearstead": ["clearstead"],
    "Marquette Associates": ["marquette associates"],
    "Verus": ["verus advisory", "verus investments"],
    "RVK": ["rvk, inc", "rvk inc", "r.v. kuhns", "rvk"],
    "Bessemer Trust": ["bessemer trust"],
    "Brown Advisory": ["brown advisory"],
    "Glenmede": ["glenmede"],
    "Hall Capital Partners": ["hall capital partners"],
    "Jasper Ridge Partners": ["jasper ridge"],
    "LGT Capital Partners": ["lgt capital"],
    "OCIO / Outsourced CIO (Unspecified)": [],
    "BNY Investments / Insight": ["insight investment", "bny mellon investment", "mellon investments"],
    "Fidelity Institutional": ["fidelity institutional", "strategic advisers"],
    "T. Rowe Price": ["t. rowe price"],
    "PIMCO": ["pimco", "pacific investment management"],
    "Wellington Management": ["wellington management"],
    "Conning": ["conning, inc", "conning asset", "conning"],
    "NEAM (New England Asset Management)": ["new england asset management", "neam"],
    "AAM (Asset Allocation & Management)": ["asset allocation & management", "aam insurance"],
    "SLC Management": ["slc management", "sun life capital"],
    "MetLife Investment Management": ["metlife investment management"],
    "Barings": ["barings"],
    "Western Asset": ["western asset"],
    "Loomis Sayles": ["loomis sayles", "loomis, sayles"],
    "Payden & Rygel": ["payden & rygel", "payden and rygel"],
    "Income Research + Management": ["income research + management", "income research and management", "ir+m"],
    "PGIM": ["pgim", "prudential investment management"],
    "Amundi US": ["amundi us", "pioneer investments"],
    "Allspring Global Investments": ["allspring"],
    "Nuveen": ["nuveen"],
    "Voya Investment Management": ["voya investment management"],
    "Segal Marco Advisors": ["segal marco"],
    "AndCo / Mariner Institutional": ["mariner institutional", "andco consulting"],
    "Fiducient Advisors": ["fiducient advisors", "diMeo schneider"],
    "Captrust": ["captrust"],
    "Multnomah Group": ["multnomah group"],
    "Pavilion / Mercer": ["pavilion advisory"],
    "Angeles Investment Advisors": ["angeles investment"],
    "Colonial Consulting": ["colonial consulting"],
    "Monticello Associates": ["monticello associates"],
    "Vergence / Canterbury": ["canterbury consulting"],
    "Wurts / Verus": ["wurts & associates"],
}

# Firms that are primarily non-discretionary consultants (though many also offer OCIO)
PRIMARY_CONSULTANTS = {
    "NEPC",
    "Callan",
    "Meketa Investment Group",
    "RVK",
    "Verus",
    "Marquette Associates",
    "Segal Marco Advisors",
    "AndCo / Mariner Institutional",
    "Fiducient Advisors",
    "Captrust",
    "Angeles Investment Advisors",
    "Colonial Consulting",
    "Monticello Associates",
    "Vergence / Canterbury",
    "FEG Investment Advisors",
    "Prime Buchholz",
    "Crewcial Partners",
    "Clearstead",
    "Wilshire",
}

# Firms that primarily appear as single-sleeve asset managers on Form 5500 / 990
# (unless explicitly labelled OCIO / discretionary total-portfolio fiduciary)
SINGLE_SLEEVE_MANAGERS = {
    "PIMCO",
    "Wellington Management",
    "Western Asset",
    "Loomis Sayles",
    "Payden & Rygel",
    "Income Research + Management",
    "PGIM",
    "Amundi US",
    "Allspring Global Investments",
    "Nuveen",
    "Voya Investment Management",
    "Barings",
    "T. Rowe Price",
    "MetLife Investment Management",
    "BNY Investments / Insight",
}

# Non-investment service providers (audit, legal, IT, management consulting, construction, staffing)
# that frequently appear in Form 990 Part VII Sec B and Form 5500 Schedule C
NON_INVESTMENT_VENDOR_BLOCKLIST = (
    "mckinsey",
    "boston consulting",
    "bain & company",
    "deloitte",
    "pricewaterhouse",
    "pwc",
    "ernst & young",
    "kpmg",
    "grant thornton",
    "bdo usa",
    "rsm us",
    "cherry bekaert",
    "crowe llp",
    "plumbing",
    "construction",
    "architects",
    "staffing",
    "accenture",
    "cognizant",
    "infosys",
    "epic systems",
    "cerner",
    "broadridge",
    "elevated resources",
    "escape velocity",
    "oracle",
    "salesforce",
    "workday",
    "microsoft",
    "amazon web",
    "google",
    "sodexo",
    "aramark",
    "compass group",
    "law offices",
    "attorneys",
    "skadden",
    "kirkland & ellis",
    "latham & watkins",
    "ropes & gray",
    "proskauer",
    "groom law",
    "morgan lewis",
    "milliman",  # actuarial unless explicitly investment consulting
    "buck consultants",
    "segal company",
)

# Insurance-specialized general account OCIOs / asset managers
INSURANCE_OCIOS = {
    "NEAM (New England Asset Management)",
    "Conning",
    "AAM (Asset Allocation & Management)",
    "SLC Management",
    "Goldman Sachs Asset Management",
    "BlackRock",
    "Wellington Management",
    "PIMCO",
    "MetLife Investment Management",
    "Barings",
    "PGIM",
    "Western Asset",
    "Income Research + Management",
    "Payden & Rygel",
    "J.P. Morgan Asset Management",
    "Voya Investment Management",
    "Nuveen",
}

KNOWN_CUSTODIANS = [
    "Northern Trust",
    "State Street",
    "BNY Mellon",
    "Bank of New York",
    "JPMorgan Chase",
    "U.S. Bank",
    "US Bank",
    "PNC Bank",
    "Wells Fargo Bank",
    "Fifth Third Bank",
    "Wilmington Trust",
    "Comerica",
    "Truist",
    "SEI Private Trust",
    "Charles Schwab",
    "Fidelity Management Trust",
]

# Keywords indicating investment-related service providers in 990 Part VII Sec B / 5500 Sch C
INVESTMENT_SERVICE_KEYWORDS = (
    "invest",
    "ocio",
    "asset mgmt",
    "asset management",
    "capital management",
    "advis",
    "consult",
    "endowment",
    "portfolio",
    "fund management",
    "trustee",
    "custod",
    "fiduciary",
    "wealth",
    "pension",
    "actuar",
    "private equity",
    "hedge",
    "fixed income",
)

# Keywords indicating investment/CIO leadership in Form 990 Part VII Sec A or web bios
INVESTMENT_ROLE_PATTERNS = [
    ("cio", r"\b(chief investment officer|\bcio\b|head of investments|managing director.*invest|vp.*invest|vice president.*invest|director of investments)\b"),
    ("investment_committee", r"\b(investment committee|chair.*investment|finance\s*(?:&|and)\s*investment)\b"),
    ("cfo_treasurer", r"\b(chief financial officer|\bcfo\b|treasurer|vp.*finance|vice president.*finance|svp.*finance|evp.*finance)\b"),
    ("investment_staff", r"\b(portfolio manager|investment officer|investment analyst|investment director|director.*treasury|assistant treasurer)\b"),
]


def normalize_name(name: str) -> str:
    """Canonical lowercase alphanumeric name for fuzzy matching and deduplication."""
    s = (name or "").lower().strip()
    s = re.sub(r"\b(inc|incorporated|corp|corporation|llc|llp|lp|ltd|co|company|the|of|and|for)\b", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def stable_id(*parts: str) -> str:
    raw = "|".join((p or "").strip().lower() for p in parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def match_known_firms(text: str) -> List[str]:
    """Return canonical OCIO/consultant/manager firm names matched in arbitrary text."""
    if not text:
        return []
    low = text.lower()
    matched: List[str] = []
    for canonical, aliases in KNOWN_OCIOS.items():
        for alias in aliases:
            if not alias:
                continue
            # Require word boundaries for short aliases to prevent false positives (e.g. 'sei', 'aon', 'wtw', 'rvk')
            if len(alias) <= 6:
                if re.search(r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9])", low):
                    matched.append(canonical)
                    break
            else:
                if alias in low:
                    matched.append(canonical)
                    break
    return matched


def classify_contact_role(title: str) -> Optional[str]:
    if not title:
        return None
    low = title.lower()
    for role, pattern in INVESTMENT_ROLE_PATTERNS:
        if re.search(pattern, low):
            return role
    return None


@dataclass
class InstitutionRecord:
    id: str
    name: str
    segment: str
    sub_segment: Optional[str] = None
    ein: Optional[str] = None
    cik: Optional[str] = None
    dol_plan_num: Optional[str] = None
    ppd_id: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    website: Optional[str] = None
    aum_usd: Optional[float] = None
    aum_as_of_year: Optional[int] = None
    opportunity_score: float = 0.0
    score_breakdown: List[Dict[str, Any]] = field(default_factory=list)
    enrichment_status: str = "discovered"
    source_name: Optional[str] = None
    source_url: Optional[str] = None
    raw_meta: Dict[str, Any] = field(default_factory=dict)

    def to_row(self) -> Dict[str, Any]:
        d = asdict(self)
        d["normalized_name"] = normalize_name(self.name)
        return d


@dataclass
class IntelProfileRecord:
    institution_id: str
    current_ocio: Optional[str] = None
    ocio_tenure_years: Optional[float] = None
    ocio_source: Optional[str] = None
    investment_consultant: Optional[str] = None
    consultant_tenure_years: Optional[float] = None
    consultant_source: Optional[str] = None
    custodian: Optional[str] = None
    incumbent_managers: List[Dict[str, Any]] = field(default_factory=list)
    asset_allocation: Dict[str, float] = field(default_factory=dict)
    allocation_as_of: Optional[str] = None
    total_fees_usd: Optional[float] = None
    estimated_fee_bps: Optional[float] = None
    funded_ratio_pct: Optional[float] = None
    discount_rate_pct: Optional[float] = None
    eroa_pct: Optional[float] = None
    return_1yr_pct: Optional[float] = None
    return_5yr_pct: Optional[float] = None
    return_10yr_pct: Optional[float] = None
    spending_rate_pct: Optional[float] = None
    net_inv_yield_pct: Optional[float] = None
    active_rfp: bool = False
    dossier_summary: Optional[str] = None
    citations: List[Dict[str, Any]] = field(default_factory=list)
    historical_filings: List[Dict[str, Any]] = field(default_factory=list)
    insights: List[Dict[str, Any]] = field(default_factory=list)
    peer_benchmarks: Dict[str, Any] = field(default_factory=dict)

    def to_row(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class MandateEventRecord:
    institution_id: Optional[str]
    institution_name: Optional[str]
    event_type: str
    headline: str
    snippet: Optional[str] = None
    source_publication: Optional[str] = None
    source_url: Optional[str] = None
    published_date: Optional[str] = None
    entities_mentioned: List[str] = field(default_factory=list)
    mandate_size_usd: Optional[float] = None
    confidence: float = 0.7
    id: Optional[str] = None

    def to_row(self) -> Dict[str, Any]:
        row_id = self.id or stable_id(
            self.institution_id or self.institution_name or "market",
            self.event_type,
            self.headline,
            self.published_date or "",
        )
        d = asdict(self)
        d["id"] = row_id
        return d


@dataclass
class ContactRecord:
    institution_id: str
    full_name: str
    title: str
    role_category: Optional[str] = None
    compensation_usd: Optional[float] = None
    email: Optional[str] = None
    linkedin_url: Optional[str] = None
    source_name: Optional[str] = None
    source_url: Optional[str] = None
    as_of_year: Optional[int] = None
    id: Optional[str] = None

    def to_row(self) -> Dict[str, Any]:
        row_id = self.id or stable_id(self.institution_id, normalize_name(self.full_name), self.title.lower())
        d = asdict(self)
        d["id"] = row_id
        if not d["role_category"]:
            d["role_category"] = classify_contact_role(self.title)
        return d
