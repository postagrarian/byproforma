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
