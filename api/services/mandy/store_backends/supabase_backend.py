from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from services.mandy.store_backends.analytics import aggregate_summary_from_rows


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class SupabaseBackend:
    """Supabase PostgREST backend with reconnect resilience on all calls and paginated reads."""

    # Slim profile columns for list views — excludes heavy JSONB blobs
    # (historical_filings, insights, dossier_summary, citations, peer_benchmarks).
    LIST_PROFILE_COLUMNS = (
        "institution_id, asset_allocation, active_rfp, current_ocio, "
        "investment_consultant, funded_ratio_pct, estimated_fee_bps"
    )

    def __init__(self) -> None:
        from db.supabase import get_client

        self._lock = threading.Lock()
        self._sb = get_client()
        self._mark_stale_runs_interrupted()

    def _mark_stale_runs_interrupted(self) -> None:
        """Close out 'running' agent runs orphaned by deploys/restarts.

        Without this, run rows frozen at status='running' make the UI believe
        a pipeline is active forever and poll/refetch every 6 seconds.
        Best-effort: never blocks startup.
        """
        try:
            cutoff = datetime.now(timezone.utc).timestamp() - 6 * 3600
            cutoff_iso = datetime.fromtimestamp(cutoff, tz=timezone.utc).isoformat()
            self._call(
                lambda sb: sb.table("mandy_agent_runs")
                .update({"status": "interrupted", "error_message": "interrupted by process restart"})
                .eq("status", "running")
                .lt("started_at", cutoff_iso)
                .execute()
            )
        except Exception:
            pass

    def _reset_sb(self) -> None:
        import db.supabase as sb_mod

        with self._lock:
            sb_mod._client = None
            self._sb = sb_mod.get_client()

    # ── Shared profile filter index ─────────────────────────────────────────
    # ocio/consultant/has_rfp/q filters match against profile text in Python;
    # a short-TTL snapshot means one table scan serves all filters instead of
    # one scan per request. Filter staleness ≤ TTL after an enriching write.
    _PROFILE_INDEX_TTL_S = 120.0
    _profile_index_cache: Optional[Tuple[float, List[Dict[str, Any]]]] = None
    _PROFILE_INDEX_COLUMNS = (
        "institution_id, current_ocio, investment_consultant, "
        "custodian, incumbent_managers, active_rfp"
    )

    def _get_profile_index(self) -> List[Dict[str, Any]]:
        with self._lock:
            cached = self._profile_index_cache
            if cached and (time.monotonic() - cached[0]) < self._PROFILE_INDEX_TTL_S:
                return cached[1]
        rows = self._select_all("mandy_intel_profiles", self._PROFILE_INDEX_COLUMNS)
        with self._lock:
            self._profile_index_cache = (time.monotonic(), rows)
        return rows

    def _call(self, fn):
        try:
            return fn(self._sb)
        except Exception as exc:
            msg = str(exc).lower()
            if any(
                k in msg
                for k in (
                    "server disconnected",
                    "connection",
                    "broken pipe",
                    "reset by peer",
                    "remoteprotocol",
                    "timeout",
                )
            ):
                self._reset_sb()
                return fn(self._sb)
            raise

    def _select_all(self, table: str, columns: str, page_size: int = 1000) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        start = 0
        while True:
            res = self._call(
                lambda sb, s=start: sb.table(table).select(columns).range(s, s + page_size - 1).execute()
            )
            batch = res.data or []
            out.extend(batch)
            if len(batch) < page_size:
                break
            start += page_size
        return out

    def _existing_institution_status(self, ids: List[str]) -> Dict[str, Dict[str, Any]]:
        """Fetch current enrichment_status/last_enriched_at for the given ids."""
        out: Dict[str, Dict[str, Any]] = {}
        for i in range(0, len(ids), 500):
            chunk = ids[i : i + 500]
            res = self._call(
                lambda sb, c=chunk: sb.table("mandy_institutions")
                .select("id,enrichment_status,last_enriched_at")
                .in_("id", c)
                .execute()
            )
            for row in (getattr(res, "data", None) or []):
                out[row["id"]] = row
        return out

    def upsert_institutions(self, rows: List[Dict[str, Any]]) -> int:
        if not rows:
            return 0
        now = _now_iso()
        # PostgREST upsert replaces every submitted column, which would
        # downgrade enrichment_status when scouts/filing agents re-upsert.
        # Mirror the SQLite CASE merge: never lose 'enriched'; only upgrade
        # 'discovered' -> 'filing_extracted'; keep last_enriched_at when
        # the incoming row doesn't carry one.
        existing = self._existing_institution_status([r["id"] for r in rows if r.get("id")])
        payload = []
        for r in rows:
            row = dict(r, updated_at=now)
            cur = existing.get(row.get("id"))
            if cur is not None:
                new_status = row.get("enrichment_status")
                cur_status = cur.get("enrichment_status")
                if new_status == "enriched":
                    pass
                elif new_status == "filing_extracted" and cur_status == "discovered":
                    pass
                else:
                    row["enrichment_status"] = cur_status
                if row.get("last_enriched_at") is None and cur.get("last_enriched_at"):
                    row["last_enriched_at"] = cur["last_enriched_at"]
            payload.append(row)
        for i in range(0, len(payload), 200):
            chunk = payload[i : i + 200]
            self._call(lambda sb, c=chunk: sb.table("mandy_institutions").upsert(c, on_conflict="id").execute())
        return len(payload)

    def upsert_profiles(self, rows: List[Dict[str, Any]]) -> int:
        if not rows:
            return 0
        now = _now_iso()
        # Postgres 21000: one INSERT..ON CONFLICT statement cannot touch the
        # same key twice — collapse duplicates by conflict key (last wins).
        dedup: Dict[str, Dict[str, Any]] = {}
        for r in rows:
            dedup[r["institution_id"]] = dict(r, updated_at=now)
        payload = list(dedup.values())
        for i in range(0, len(payload), 100):
            chunk = payload[i : i + 100]
            self._call(
                lambda sb, c=chunk: sb.table("mandy_intel_profiles").upsert(c, on_conflict="institution_id").execute()
            )
        return len(payload)

    def upsert_events(self, rows: List[Dict[str, Any]]) -> int:
        if not rows:
            return 0
        now = _now_iso()
        # Collapse duplicate event ids (same article via RSS + Serper) — see upsert_profiles.
        dedup: Dict[str, Dict[str, Any]] = {}
        for r in rows:
            dedup[r["id"]] = dict(r, created_at=r.get("created_at") or now)
        payload = list(dedup.values())
        for i in range(0, len(payload), 200):
            chunk = payload[i : i + 200]
            self._call(lambda sb, c=chunk: sb.table("mandy_mandate_events").upsert(c, on_conflict="id").execute())
        return len(payload)

    def upsert_contacts(self, rows: List[Dict[str, Any]]) -> int:
        if not rows:
            return 0
        now = _now_iso()
        # Collapse duplicate contact ids — see upsert_profiles.
        dedup: Dict[str, Dict[str, Any]] = {}
        for r in rows:
            dedup[r["id"]] = dict(r, updated_at=now)
        payload = list(dedup.values())
        for i in range(0, len(payload), 200):
            chunk = payload[i : i + 200]
            self._call(lambda sb, c=chunk: sb.table("mandy_contacts").upsert(c, on_conflict="id").execute())
        return len(payload)

    def log_run_start(self, run_id: str, agent_name: str, stage: str, params: Dict[str, Any]) -> None:
        row = {
            "id": run_id,
            "agent_name": agent_name,
            "stage": stage,
            "status": "running",
            "params": params,
            "items_processed": 0,
            "items_upserted": 0,
            "error_message": None,
            "started_at": _now_iso(),
            "finished_at": None,
        }
        self._call(lambda sb: sb.table("mandy_agent_runs").upsert(row, on_conflict="id").execute())

    def log_run_finish(
        self,
        run_id: str,
        status: str,
        items_processed: int = 0,
        items_upserted: int = 0,
        error_message: Optional[str] = None,
    ) -> None:
        self._call(
            lambda sb: sb.table("mandy_agent_runs")
            .update(
                {
                    "status": status,
                    "items_processed": items_processed,
                    "items_upserted": items_upserted,
                    "error_message": error_message,
                    "finished_at": _now_iso(),
                }
            )
            .eq("id", run_id)
            .execute()
        )

    def get_institution(self, institution_id: str) -> Optional[Dict[str, Any]]:
        res = self._call(
            lambda sb: sb.table("mandy_institutions").select("*").eq("id", institution_id).limit(1).execute()
        )
        return res.data[0] if res.data else None

    def get_institutions_by_ids(self, institution_ids: List[str]) -> List[Dict[str, Any]]:
        if not institution_ids:
            return []
        rows: List[Dict[str, Any]] = []
        for i in range(0, len(institution_ids), 200):
            chunk = institution_ids[i : i + 200]
            res = self._call(
                lambda sb, c=chunk: sb.table("mandy_institutions").select("*").in_("id", c).execute()
            )
            rows.extend(res.data or [])
        by_id = {r["id"]: r for r in rows}
        return [by_id[iid] for iid in institution_ids if iid in by_id]

    def get_profile(self, institution_id: str) -> Optional[Dict[str, Any]]:
        res = self._call(
            lambda sb: sb.table("mandy_intel_profiles").select("*").eq("institution_id", institution_id).limit(1).execute()
        )
        return res.data[0] if res.data else None

    def get_profiles_map(self, institution_ids: List[str], columns: str = "*") -> Dict[str, Dict[str, Any]]:
        if not institution_ids:
            return {}
        out: Dict[str, Dict[str, Any]] = {}
        for i in range(0, len(institution_ids), 200):
            chunk = institution_ids[i : i + 200]
            res = self._call(
                lambda sb, c=chunk, col=columns: sb.table("mandy_intel_profiles").select(col).in_("institution_id", c).execute()
            )
            for p in res.data or []:
                out[p["institution_id"]] = p
        return out

    def get_contacts(self, institution_id: str) -> List[Dict[str, Any]]:
        res = self._call(
            lambda sb: sb.table("mandy_contacts").select("*").eq("institution_id", institution_id).execute()
        )
        return res.data or []

    def get_events(
        self,
        institution_id: Optional[str] = None,
        event_type: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        def _run(sb):
            q = sb.table("mandy_mandate_events").select("*")
            if institution_id:
                q = q.eq("institution_id", institution_id)
            if event_type:
                q = q.eq("event_type", event_type)
            return q.order("published_date", desc=True).limit(limit).execute()

        res = self._call(_run)
        return res.data or []

    def list_institutions(
        self,
        *,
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
    ) -> Tuple[List[Dict[str, Any]], int]:
        matched_profile_ids: Optional[set] = None
        if ocio or consultant or has_rfp is True:
            all_profs = self._get_profile_index()
            matched_profile_ids = set()
            for p in all_profs:
                if ocio and ocio.lower() not in (p.get("current_ocio") or "").lower():
                    continue
                if consultant and consultant.lower() not in (p.get("investment_consultant") or "").lower():
                    continue
                if has_rfp is True and not p.get("active_rfp"):
                    continue
                matched_profile_ids.add(p["institution_id"])
            if not matched_profile_ids:
                return [], 0

        q_profile_ids: List[str] = []
        if q:
            ql = q.lower()
            all_profs = self._get_profile_index()
            for p in all_profs:
                blob = " ".join(
                    [
                        p.get("current_ocio") or "",
                        p.get("investment_consultant") or "",
                        p.get("custodian") or "",
                        json.dumps(p.get("incumbent_managers") or []),
                    ]
                ).lower()
                if ql in blob:
                    q_profile_ids.append(p["institution_id"])

        def _exec(sb, off: int):
            query = sb.table("mandy_institutions").select("*", count="exact")
            if segment:
                query = query.eq("segment", segment)
            if sub_segment:
                query = query.eq("sub_segment", sub_segment)
            if state:
                query = query.eq("state", state.upper())
            if min_aum is not None:
                query = query.gte("aum_usd", min_aum)
            if max_aum is not None:
                query = query.lte("aum_usd", max_aum)
            if enrichment_status:
                query = query.eq("enrichment_status", enrichment_status)
            if matched_profile_ids is not None:
                query = query.in_("id", list(matched_profile_ids))
            if q:
                if q_profile_ids:
                    safe_q = q.replace(",", " ")
                    ids_csv = ",".join(q_profile_ids[:200])
                    query = query.or_(f"name.ilike.%{safe_q}%,id.in.({ids_csv})")
                else:
                    query = query.ilike("name", f"%{q}%")
            if sort_by == "score_desc":
                query = query.order("opportunity_score", desc=True).order("aum_usd", desc=True)
            elif sort_by == "name_asc":
                query = query.order("name", desc=False)
            elif sort_by == "aum_asc":
                query = query.order("aum_usd", desc=False)
            else:
                query = query.order("aum_usd", desc=True)
            return query

        # PostgREST hard-caps a single response at 1000 rows; paginate past it.
        page = 1000
        items: List[Dict[str, Any]] = []
        total: Optional[int] = None
        off = offset
        remaining = limit
        while remaining > 0:
            step = min(page, remaining)
            res = self._call(lambda sb, o=off, s=step: _exec(sb, o).range(o, o + s - 1).execute())
            batch = res.data or []
            items.extend(batch)
            if total is None:
                total = res.count
            if len(batch) < step:
                break
            off += step
            remaining -= step
        ids = [x["id"] for x in items]
        profs = self.get_profiles_map(ids, columns=self.LIST_PROFILE_COLUMNS) if ids else {}
        merged = [{**inst, "profile": profs.get(inst["id"]) or None} for inst in items]
        return merged, (total if total is not None else len(merged))

    def list_runs(self, limit: int = 30) -> List[Dict[str, Any]]:
        res = self._call(
            lambda sb: sb.table("mandy_agent_runs").select("*").order("started_at", desc=True).limit(limit).execute()
        )
        return res.data or []

    def get_summary(self) -> Dict[str, Any]:
        inst = self._select_all("mandy_institutions", "segment, aum_usd, enrichment_status")
        profs = self._select_all("mandy_intel_profiles", "current_ocio, investment_consultant, active_rfp")
        events_res = self._call(lambda sb: sb.table("mandy_mandate_events").select("id", count="exact").limit(1).execute())
        contacts_res = self._call(lambda sb: sb.table("mandy_contacts").select("id", count="exact").limit(1).execute())
        ev_cnt = events_res.count if events_res.count is not None else len(self._select_all("mandy_mandate_events", "id"))
        ct_cnt = contacts_res.count if contacts_res.count is not None else len(self._select_all("mandy_contacts", "id"))
        return aggregate_summary_from_rows(inst, profs, ev_cnt, ct_cnt, backend="supabase")

    def get_competitor_rows(self) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
        insts = self._select_all(
            "mandy_institutions",
            "id, name, segment, sub_segment, state, aum_usd, aum_as_of_year, opportunity_score",
        )
        profs = self._select_all(
            "mandy_intel_profiles",
            "institution_id, current_ocio, investment_consultant, custodian, incumbent_managers, "
            "estimated_fee_bps, total_fees_usd, return_1yr_pct, return_5yr_pct, return_10yr_pct, "
            "net_inv_yield_pct, historical_filings",
        )
        inst_map = {r["id"]: r for r in insts}
        return [(inst_map[p["institution_id"]], p) for p in profs if p["institution_id"] in inst_map]

    def get_report_pdfs_rows(self) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
        insts = self._select_all(
            "mandy_institutions",
            "id, name, segment, sub_segment, state, aum_usd, last_enriched_at",
        )
        profs = self._select_all(
            "mandy_intel_profiles",
            "institution_id, current_ocio, investment_consultant, citations, updated_at",
        )
        inst_map = {r["id"]: r for r in insts}
        return [(inst_map[p["institution_id"]], p) for p in profs if p["institution_id"] in inst_map]

    def get_all_enriched_pairs(self) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
        insts = self._select_all("mandy_institutions", "*")
        profs = self._select_all("mandy_intel_profiles", "*")
        imap = {r["id"]: r for r in insts}
        return [(imap[p["institution_id"]], p) for p in profs if p["institution_id"] in imap]

    def get_name_index_rows(self) -> List[Dict[str, Any]]:
        return self._select_all("mandy_institutions", "id, name, normalized_name, segment, aum_usd")

    def get_bundle_index_rows(self) -> List[Dict[str, Any]]:
        return self._select_all(
            "mandy_institutions",
            "id, name, normalized_name, segment, sub_segment, ein, cik, dol_plan_num, city, state, website, aum_usd, aum_as_of_year, opportunity_score, enrichment_status, raw_meta",
        )
