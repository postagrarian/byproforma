from __future__ import annotations

import re
from typing import Any, Dict, List, Set

from services.mandy.models import normalize_name

_PLAN_SUFFIX_RE = re.compile(
    r"\b("
    r"defined benefit pension plan|defined benefit plan|retirement benefit plan|"
    r"employees retirement system|employee retirement system|retirement system|"
    r"retirement plan|pension plan|pension fund|pension trust|benefit plan|"
    r"benefit system|master trust|investment trust"
    r")\b",
    re.I,
)

_GENERIC_STEMS = {
    "state", "city", "county", "national", "american", "united", "general",
    "employees", "teachers", "police", "fire", "public", "municipal",
    "foundation", "endowment", "hospital", "health", "insurance", "retirement",
    "pension", "university", "college",
}


def canonical_parent_stem(inst: Dict[str, Any]) -> str:
    """Extract a conservative parent sponsor stem for linking sibling entities."""
    raw_meta = inst.get("raw_meta") or {}
    sponsor = (raw_meta.get("sponsor_name") or "").strip()
    base = sponsor or (inst.get("name") or "")
    stripped = _PLAN_SUFFIX_RE.sub(" ", base)
    norm = normalize_name(stripped)
    if len(norm) < 10 or norm in _GENERIC_STEMS:
        return ""
    return norm


def build_entity_bundles(
    institutions: List[Dict[str, Any]],
) -> Dict[str, Dict[str, Any]]:
    """
    Group related institutions (shared EIN, shared CIK, or identical parent sponsor stem)
    via union-find. Returns mapping institution_id -> bundle summary dict:
      {bundle_key, bundle_label, bundle_count, bundle_aum_usd, member_ids}
    """
    n = len(institutions)
    if n == 0:
        return {}

    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    by_ein: Dict[str, int] = {}
    by_cik: Dict[str, int] = {}
    by_stem: Dict[str, int] = {}

    for idx, inst in enumerate(institutions):
        ein = (inst.get("ein") or "").strip()
        if ein and ein != "000000000":
            ein_pad = ein.zfill(9)
            if ein_pad in by_ein:
                union(idx, by_ein[ein_pad])
            else:
                by_ein[ein_pad] = idx

        cik = (inst.get("cik") or "").strip()
        if cik and cik != "0000000000":
            cik_pad = cik.zfill(10)
            if cik_pad in by_cik:
                union(idx, by_cik[cik_pad])
            else:
                by_cik[cik_pad] = idx

        stem = canonical_parent_stem(inst)
        if stem:
            if stem in by_stem:
                union(idx, by_stem[stem])
            else:
                by_stem[stem] = idx

    groups: Dict[int, List[int]] = {}
    for idx in range(n):
        groups.setdefault(find(idx), []).append(idx)

    out: Dict[str, Dict[str, Any]] = {}
    for member_indices in groups.values():
        members = [institutions[i] for i in member_indices]
        members.sort(key=lambda r: -(float(r.get("aum_usd") or 0.0)))
        lead = members[0]
        total_aum = round(sum(float(m.get("aum_usd") or 0.0) for m in members), 2)
        member_ids = [m["id"] for m in members]
        segments = sorted({m.get("segment") or "" for m in members if m.get("segment")})
        label = canonical_parent_stem(lead).title() if len(members) > 1 and canonical_parent_stem(lead) else lead["name"]
        if len(members) > 1 and len(label) < 4:
            label = lead["name"]
        bundle_key = f"bundle:{lead['id']}"
        info = {
            "bundle_key": bundle_key,
            "bundle_label": label,
            "bundle_count": len(members),
            "bundle_aum_usd": total_aum,
            "bundle_segments": segments,
            "member_ids": member_ids,
        }
        for mid in member_ids:
            out[mid] = info
    return out


def find_related_indices(
    target: Dict[str, Any],
    all_institutions: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Return sibling institutions belonging to the same bundle as `target` (excluding `target` itself)."""
    bundles = build_entity_bundles(all_institutions)
    info = bundles.get(target["id"])
    if not info or info["bundle_count"] <= 1:
        return []
    member_set: Set[str] = set(info["member_ids"]) - {target["id"]}
    siblings = [i for i in all_institutions if i["id"] in member_set]
    siblings.sort(key=lambda r: -(float(r.get("aum_usd") or 0.0)))
    return siblings
