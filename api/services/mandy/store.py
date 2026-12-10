from __future__ import annotations

import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from services.mandy.bundling import build_entity_bundles
from services.mandy.fidelity import compute_fidelity_score
from services.mandy.models import normalize_name
from services.mandy.utils import is_noisy_signal_headline
from services.mandy.store_backends import (
    SqliteBackend,
    SupabaseBackend,
    aggregate_competitors,
    aggregate_insights,
    aggregate_report_pdfs,
)

API_DIR = Path(__file__).resolve().parents[2]
DEFAULT_SQLITE_PATH = API_DIR / "data" / "mandy.db"

_GENERIC_INSTITUTION_NAMES = {
    "foundation", "endowment", "retirement", "pension", "hospital",
    "health", "insurance", "trust", "university", "college",
    "community foundation", "health system", "medical center",
    "pension plan", "pension fund", "retirement system",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _use_supabase() -> bool:
    if os.environ.get("MANDY_STORAGE", "").lower() == "sqlite":
        return False
    return bool(os.environ.get("SUPABASE_URL") and os.environ.get("SUPABASE_SERVICE_KEY"))


class MandyStore:
    """
    Dual-backend repository facade for Mandy with short-TTL read caching,
    batch operations, entity bundling, and data fidelity scoring.
    """

    def __init__(
        self,
        sqlite_path: Optional[Path] = None,
        force_sqlite: bool = False,
        # 300s TTL: writes call invalidate_cache() anyway, so this only avoids
        # cold rebuilds of summary/competitors/insights between idle periods.
        cache_ttl_s: float = 300.0,
    ):
        self.backend = "sqlite" if (force_sqlite or not _use_supabase()) else "supabase"
        self.sqlite_path = Path(sqlite_path) if sqlite_path else DEFAULT_SQLITE_PATH
        self.cache_ttl_s = cache_ttl_s
        self._cache_lock = threading.Lock()
        self._cache: Dict[str, Tuple[float, Any]] = {}
        self._impl = (
            SqliteBackend(self.sqlite_path)
            if self.backend == "sqlite"
            else SupabaseBackend()
        )

    def _get_cached(self, key: str) -> Optional[Any]:
        if self.cache_ttl_s <= 0:
            return None
        with self._cache_lock:
            entry = self._cache.get(key)
            if entry and (time.monotonic() - entry[0]) < self.cache_ttl_s:
                return entry[1]
        return None

    def _set_cached(self, key: str, value: Any) -> Any:
        if self.cache_ttl_s > 0:
            with self._cache_lock:
                self._cache[key] = (time.monotonic(), value)
        return value

    def invalidate_cache(self) -> None:
        with self._cache_lock:
            self._cache.clear()

    # ── Writes (invalidate read caches) ──────────────────────────────────────

    def upsert_institutions(self, rows: List[Dict[str, Any]]) -> int:
        n = self._impl.upsert_institutions(rows)
        if n:
            self.invalidate_cache()
        return n

    def upsert_profile(self, row: Dict[str, Any]) -> None:
        self._impl.upsert_profiles([row])
        self.invalidate_cache()

    def upsert_profiles(self, rows: List[Dict[str, Any]]) -> int:
        n = self._impl.upsert_profiles(rows)
        if n:
            self.invalidate_cache()
        return n

    def upsert_events(self, rows: List[Dict[str, Any]]) -> int:
        n = self._impl.upsert_events(rows)
        if n:
            self.invalidate_cache()
        return n

    def upsert_contacts(self, rows: List[Dict[str, Any]]) -> int:
        n = self._impl.upsert_contacts(rows)
        if n:
            self.invalidate_cache()
        return n

    def log_run_start(self, run_id: str, agent_name: str, stage: str, params: Dict[str, Any]) -> None:
        self._impl.log_run_start(run_id, agent_name, stage, params)

    def log_run_finish(
        self,
        run_id: str,
        status: str,
        items_processed: int = 0,
        items_upserted: int = 0,
        error_message: Optional[str] = None,
    ) -> None:
        self._impl.log_run_finish(
            run_id,
            status,
            items_processed=items_processed,
            items_upserted=items_upserted,
            error_message=error_message,
        )
        self.invalidate_cache()

    # ── Entity Bundling Index ────────────────────────────────────────────────

    def _get_bundle_index(self) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
        cached = self._get_cached("bundle_index")
        if cached is not None:
            return cached
        rows = self._impl.get_bundle_index_rows()
        by_id = {r["id"]: r for r in rows}
        bundles = build_entity_bundles(rows)
        return self._set_cached("bundle_index", (bundles, by_id))

    def get_bundle_info(self, institution_id: str) -> Optional[Dict[str, Any]]:
        bundles, _ = self._get_bundle_index()
        return bundles.get(institution_id)

    def get_related_entities(self, institution_id: str) -> Dict[str, Any]:
        """Return bundle summary + lightweight sibling institution records for `institution_id`."""
        bundles, by_id = self._get_bundle_index()
        binfo = bundles.get(institution_id)
        if not binfo:
            return {"bundle": None, "related_entities": []}

        siblings: List[Dict[str, Any]] = []
        for mid in binfo["member_ids"]:
            if mid == institution_id:
                continue
            row = by_id.get(mid)
            if row:
                siblings.append(
                    {
                        "id": row["id"],
                        "name": row["name"],
                        "segment": row["segment"],
                        "sub_segment": row.get("sub_segment"),
                        "state": row.get("state"),
                        "aum_usd": row.get("aum_usd"),
                        "aum_as_of_year": row.get("aum_as_of_year"),
                        "opportunity_score": row.get("opportunity_score") or 0.0,
                        "enrichment_status": row.get("enrichment_status") or "discovered",
                        "ein": row.get("ein"),
                        "cik": row.get("cik"),
                        "dol_plan_num": row.get("dol_plan_num"),
                    }
                )
        return {
            "bundle": binfo,
            "related_entities": siblings,
        }

    # ── Direct & Batch Reads ─────────────────────────────────────────────────

    def get_institution(self, institution_id: str) -> Optional[Dict[str, Any]]:
        return self._impl.get_institution(institution_id)

    def get_institutions_by_ids(self, institution_ids: List[str]) -> List[Dict[str, Any]]:
        return self._impl.get_institutions_by_ids(institution_ids)

    def get_profile(self, institution_id: str) -> Optional[Dict[str, Any]]:
        return self._impl.get_profile(institution_id)

    def get_profiles_map(self, institution_ids: List[str]) -> Dict[str, Dict[str, Any]]:
        return self._impl.get_profiles_map(institution_ids)

    def get_contacts(self, institution_id: str) -> List[Dict[str, Any]]:
        return self._impl.get_contacts(institution_id)

    def get_events(
        self,
        institution_id: Optional[str] = None,
        event_type: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        raw = self._impl.get_events(
            institution_id=institution_id,
            event_type=event_type,
            limit=min(400, max(limit * 2, limit)),
        )
        filtered = [
            e
            for e in raw
            if not is_noisy_signal_headline(
                e.get("headline") or "",
                e.get("snippet") or "",
                e.get("source_publication") or "",
            )
            and not (e.get("event_type") == "news" and float(e.get("confidence") or 1.0) <= 0.30)
        ]
        return filtered[:limit]

    def get_dossier(self, institution_id: str) -> Optional[Dict[str, Any]]:
        inst = self.get_institution(institution_id)
        if not inst:
            return None
        profile = self.get_profile(institution_id)
        contacts = self.get_contacts(institution_id)
        events = self.get_events(institution_id=institution_id, limit=30)
        fidelity = compute_fidelity_score(inst, profile, contacts, events)
        rel = self.get_related_entities(institution_id)
        inst["fidelity"] = fidelity
        inst["bundle"] = rel["bundle"]
        return {
            "institution": inst,
            "profile": profile,
            "contacts": contacts,
            "events": events,
            "fidelity": fidelity,
            "bundle": rel["bundle"],
            "related_entities": rel["related_entities"],
        }

    def list_institutions(
        self,
        segment: Optional[str] = None,
        sub_segment: Optional[str] = None,
        state: Optional[str] = None,
        min_aum: Optional[float] = None,
        max_aum: Optional[float] = None,
        enrichment_status: Optional[str] = None,
        ocio: Optional[str] = None,
        consultant: Optional[str] = None,
        has_rfp: Optional[bool] = None,
        q: Optional[str] = None,
        sort_by: str = "aum_desc",
        limit: int = 50,
        offset: int = 0,
        bundle_related: bool = False,
    ) -> Tuple[List[Dict[str, Any]], int]:
        backend_sort = "score_desc" if sort_by == "fidelity_desc" else sort_by
        fetch_all = bundle_related or sort_by == "fidelity_desc"
        fetch_limit = 5000 if fetch_all else limit
        fetch_offset = 0 if fetch_all else offset

        items, total = self._impl.list_institutions(
            segment=segment,
            sub_segment=sub_segment,
            state=state,
            min_aum=min_aum,
            max_aum=max_aum,
            enrichment_status=enrichment_status,
            ocio=ocio,
            consultant=consultant,
            has_rfp=has_rfp,
            q=q,
            sort_by=backend_sort,
            limit=fetch_limit,
            offset=fetch_offset,
        )

        bundles, by_id = self._get_bundle_index()
        for inst in items:
            inst["fidelity"] = compute_fidelity_score(inst, inst.get("profile"))
            binfo = bundles.get(inst["id"])
            inst["bundle"] = binfo

        if bundle_related and items:
            grouped: Dict[str, List[Dict[str, Any]]] = {}
            order_keys: List[str] = []
            for inst in items:
                bkey = (inst.get("bundle") or {}).get("bundle_key") or inst["id"]
                if bkey not in grouped:
                    grouped[bkey] = []
                    order_keys.append(bkey)
                grouped[bkey].append(inst)

            bundled_items: List[Dict[str, Any]] = []
            for bkey in order_keys:
                members = grouped[bkey]
                lead = dict(members[0])
                binfo = lead.get("bundle")
                children: List[Dict[str, Any]] = []
                if binfo and binfo["bundle_count"] > 1:
                    member_map = {m["id"]: m for m in members}
                    for mid in binfo["member_ids"]:
                        if mid == lead["id"]:
                            continue
                        row = member_map.get(mid) or by_id.get(mid)
                        if row:
                            children.append(
                                {
                                    "id": row["id"],
                                    "name": row["name"],
                                    "segment": row["segment"],
                                    "sub_segment": row.get("sub_segment"),
                                    "state": row.get("state"),
                                    "aum_usd": row.get("aum_usd"),
                                    "opportunity_score": row.get("opportunity_score") or 0.0,
                                    "enrichment_status": row.get("enrichment_status") or "discovered",
                                }
                            )
                lead["bundle_children"] = children
                bundled_items.append(lead)

            if sort_by == "fidelity_desc":
                bundled_items.sort(
                    key=lambda x: (-(x.get("fidelity") or {}).get("score", 0.0), -(x.get("aum_usd") or 0.0))
                )
            elif sort_by == "aum_desc":
                bundled_items.sort(
                    key=lambda x: -((x.get("bundle") or {}).get("bundle_aum_usd") or (x.get("aum_usd") or 0.0))
                )
            return bundled_items[offset : offset + limit], len(bundled_items)

        if sort_by == "fidelity_desc":
            items.sort(
                key=lambda x: (-(x.get("fidelity") or {}).get("score", 0.0), -(x.get("aum_usd") or 0.0))
            )
            return items[offset : offset + limit], total

        return items, total

    def list_runs(self, limit: int = 30) -> List[Dict[str, Any]]:
        return self._impl.list_runs(limit=limit)

    # ── Cached Analytical Aggregations ───────────────────────────────────────

    def get_summary(self) -> Dict[str, Any]:
        cached = self._get_cached("summary")
        if cached is not None:
            return cached
        summary = self._impl.get_summary()
        bundles, _ = self._get_bundle_index()
        unique_bundles = {b["bundle_key"]: b for b in bundles.values()}
        multi_entity_groups = sum(1 for b in unique_bundles.values() if b["bundle_count"] > 1)
        summary["unique_entity_bundles"] = len(unique_bundles)
        summary["multi_entity_groups"] = multi_entity_groups
        return self._set_cached("summary", summary)

    def get_competitors(self, limit: int = 50) -> List[Dict[str, Any]]:
        cache_key = f"competitors:{limit}"
        cached = self._get_cached(cache_key)
        if cached is not None:
            return cached
        rows = self._impl.get_competitor_rows()
        events = self._impl.get_events(limit=500)
        return self._set_cached(cache_key, aggregate_competitors(rows, events=events, limit=limit))

    def get_report_pdfs(
        self,
        segment: Optional[str] = None,
        q: Optional[str] = None,
        parsed_only: bool = False,
        limit: int = 200,
    ) -> Dict[str, Any]:
        rows = self._get_cached("report_pdfs_rows")
        if rows is None:
            rows = self._impl.get_report_pdfs_rows()
            self._set_cached("report_pdfs_rows", rows)
        return aggregate_report_pdfs(
            rows,
            segment=segment,
            q=q,
            parsed_only=parsed_only,
            limit=limit,
        )

    def get_all_enriched_pairs(self) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
        cached = self._get_cached("enriched_pairs")
        if cached is not None:
            return cached
        return self._set_cached("enriched_pairs", self._impl.get_all_enriched_pairs())

    def get_insights(
        self,
        category: Optional[str] = None,
        severity: Optional[str] = None,
        segment: Optional[str] = None,
        limit: int = 120,
    ) -> Dict[str, Any]:
        pairs = self.get_all_enriched_pairs()
        return aggregate_insights(
            pairs,
            category=category,
            severity=severity,
            segment=segment,
            limit=limit,
        )

    def find_institution_by_name_match(self, text: str) -> Optional[Dict[str, Any]]:
        """Match a trade press headline or mention against a cached institution name index."""
        if not text:
            return None
        low = text.lower()
        norm_text = normalize_name(text)

        rows = self._get_cached("name_index")
        if rows is None:
            rows = self._impl.get_name_index_rows()
            self._set_cached("name_index", rows)

        best: Optional[Dict[str, Any]] = None
        best_len = 0
        for r in rows:
            name = r["name"]
            norm = r["normalized_name"]
            if len(norm) < 10 or norm in _GENERIC_INSTITUTION_NAMES:
                continue
            if norm in norm_text or norm in low or name.lower() in low:
                if len(norm) > best_len:
                    best = dict(r)
                    best_len = len(norm)
        return best
