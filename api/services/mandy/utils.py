from __future__ import annotations

import re
from typing import Any, Optional

_ACRONYMS = {
    "US", "USA", "LLC", "LLP", "LP", "INC", "NA", "YMCA", "YWCA", "MIT",
    "NYU", "UCLA", "USC", "UCSD", "UCSF", "UNC", "UT", "UVA", "VCU", "OSU",
    "MSU", "PSU", "LSU", "ASU", "FSU", "FIU", "UAB", "UIC", "UMC", "UPMC",
    "IU", "BCBS", "HMO", "PPO", "AFL", "CIO", "UAW", "IBEW", "SEIU", "LIUNA",
    "UFCW", "CWA", "IAM", "AFT", "NEA", "II", "III", "IV", "PC", "MD",
}


def clean_org_name(raw: str) -> str:
    """Fix mojibake and turn IRS ALL-CAPS into readable institutional casing."""
    if not raw:
        return ""
    s = raw.strip()
    if "â€" in s:
        try:
            s = s.encode("latin-1").decode("utf-8")
        except Exception:
            s = s.replace("â€™", "'").replace("â€œ", '"').replace("â€\x9d", '"')
    if s.isupper():
        words = []
        for w in s.split():
            bare = re.sub(r"[^A-Z0-9]", "", w)
            if bare in _ACRONYMS:
                words.append(w)
            elif w.lower() in {"of", "the", "and", "for", "in", "at", "to", "by", "on"} and words:
                words.append(w.lower())
            else:
                words.append(w.capitalize())
        s = " ".join(words)
    return re.sub(r"\s+", " ", s).strip()


def safe_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        return float(str(val).replace(",", "").strip())
    except Exception:
        return None


def safe_int(val: Any) -> Optional[int]:
    f = safe_float(val)
    return int(f) if f is not None else None


_safe_float = safe_float
_safe_int = safe_int

_SIGNAL_NOISE_RE = re.compile(
    r"(\b(hiring|job posting|job blast|open position|careers?|making moves|chief information officer"
    r"|healthcare it|govtech|orbie|cybersecurity|deputy cio for technology|it news|union transit"
    r"|fair contract|cfa institute|tpa rfp|recordkeeper rfp|audit rfp|product strategy head"
    r"|institutional client group|partnerships leader|head of insurance|head of ai|new president"
    r"|president,\s*ceo|reshuffles? senior)\b"
    r"|\bcto\b"
    r"|\b(uk market|pensiondanmark|australiansuper|future fund|canada taps)\b"
    r"|£"
    r"|\b(advisor|consulting firm|ocio firm|asset manager|investment firm|investment manager)\s+(hires?|names?|appoints?|taps?|promotes?)\b"
    r"|^(pgim|ifm investors|tiff|janus henderson|blackrock|mercer|aon|wtw|russell|callan|nepc|meketa|cambridge|goldman sachs|morgan stanley|j\.?p\.?\s*morgan|fidelity|segal|rvk|commonfund|verus|wilshire)\s+(im\s+)?(hires?|names?|appoints?|taps?|promotes?|reshuffles?)\b)",
    re.IGNORECASE,
)


def is_noisy_signal_headline(
    headline: str,
    snippet: str = "",
    source_publication: str = "",
) -> bool:
    """Return True for job listings, IT CIO news, vendor internal staffing, and non-US noise."""
    blob = f"{headline or ''} {snippet or ''} {source_publication or ''}".strip()
    if not blob:
        return True
    return bool(_SIGNAL_NOISE_RE.search(blob))
