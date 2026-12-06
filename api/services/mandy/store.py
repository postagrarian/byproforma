from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

API_DIR = Path(__file__).resolve().parents[2]
DEFAULT_SQLITE_PATH = API_DIR / "data" / "mandy.db"

_JSON_COLS = {
    "mandy_institutions": {"score_breakdown", "raw_meta"},
    "mandy_intel_profiles": {"incumbent_managers", "asset_allocation", "citations", "historical_filings", "insights", "peer_benchmarks"},
    "mandy_mandate_events": {"entities_mentioned"},
    "mandy_contacts": set(),
    "mandy_agent_runs": {"params"},
}

_SQLITE_DDL = """
create table if not exists mandy_institutions (
  id                text primary key,
  name              text not null,
  normalized_name   text not null,
  segment           text not null,
  sub_segment       text,
  ein               text,
  cik               text,
  dol_plan_num      text,
  ppd_id            text,
  city              text,
  state             text,
  website           text,
  aum_usd           real,
  aum_as_of_year    integer,
  opportunity_score real default 0,
  score_breakdown   text default '[]',
  enrichment_status text default 'discovered',
  source_name       text,
  source_url        text,
  raw_meta          text default '{}',
  last_enriched_at  text,
  created_at        text,
  updated_at        text
);
create index if not exists idx_mandy_inst_segment_aum on mandy_institutions (segment, aum_usd desc);
create index if not exists idx_mandy_inst_state on mandy_institutions (state);
create index if not exists idx_mandy_inst_score on mandy_institutions (opportunity_score desc);
create index if not exists idx_mandy_inst_norm on mandy_institutions (normalized_name);

create table if not exists mandy_intel_profiles (
  institution_id          text primary key,
  current_ocio            text,
  ocio_tenure_years       real,
  ocio_source             text,
  investment_consultant   text,
  consultant_tenure_years real,
  consultant_source       text,
  custodian               text,
  incumbent_managers      text default '[]',
  asset_allocation        text default '{}',
  allocation_as_of        text,
  total_fees_usd          real,
  estimated_fee_bps       real,
  funded_ratio_pct        real,
  discount_rate_pct       real,
  eroa_pct                real,
  return_1yr_pct          real,
  return_5yr_pct          real,
  return_10yr_pct         real,
  spending_rate_pct       real,
  net_inv_yield_pct       real,
  active_rfp              integer default 0,
  dossier_summary         text,
  citations               text default '[]',
  historical_filings      text default '[]',
  insights                text default '[]',
  peer_benchmarks         text default '{}',
  updated_at              text
);

create table if not exists mandy_mandate_events (
  id                  text primary key,
  institution_id      text,
  institution_name    text,
  event_type          text not null,
  headline            text not null,
  snippet             text,
  source_publication  text,
  source_url          text,
  published_date      text,
  entities_mentioned  text default '[]',
  mandate_size_usd    real,
  confidence          real default 0.7,
  created_at          text
);
create index if not exists idx_mandy_events_inst on mandy_mandate_events (institution_id, published_date desc);
create index if not exists idx_mandy_events_type on mandy_mandate_events (event_type, published_date desc);

create table if not exists mandy_contacts (
  id                  text primary key,
  institution_id      text not null,
  full_name           text not null,
  title               text not null,
  role_category       text,
  compensation_usd    real,
  email               text,
  linkedin_url        text,
  source_name         text,
  source_url          text,
  as_of_year          integer,
  updated_at          text
);
create index if not exists idx_mandy_contacts_inst on mandy_contacts (institution_id);

create table if not exists mandy_agent_runs (
  id                  text primary key,
  agent_name          text not null,
  stage               text not null,
  status              text not null,
  params              text default '{}',
  items_processed     integer default 0,
  items_upserted      integer default 0,
  error_message       text,
  started_at          text,
  finished_at         text
);
"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _use_supabase() -> bool:
    if os.environ.get("MANDY_STORAGE", "").lower() == "sqlite":
        return False
    return bool(os.environ.get("SUPABASE_URL") and os.environ.get("SUPABASE_SERVICE_KEY"))


class MandyStore:
    """
    Dual-backend repository for Mandy.
    Automatically uses Supabase on Railway (when SUPABASE_URL + SUPABASE_SERVICE_KEY exist)
    and local SQLite (`api/data/mandy.db`) locally for zero-dependency development & verification.
    """

    def __init__(self, sqlite_path: Optional[Path] = None, force_sqlite: bool = False):
        self.backend = "sqlite" if (force_sqlite or not _use_supabase()) else "supabase"
        self.sqlite_path = Path(sqlite_path) if sqlite_path else DEFAULT_SQLITE_PATH
        self._sb = None
        if self.backend == "sqlite":
            self.sqlite_path.parent.mkdir(parents=True, exist_ok=True)
            with self._conn() as conn:
                conn.executescript(_SQLITE_DDL)
                # Additive migration for existing local mandy.db files
                existing_cols = {
                    row["name"]
                    for row in conn.execute("PRAGMA table_info(mandy_intel_profiles)").fetchall()
                }
                for col, ddl_def in (
                    ("historical_filings", "text default '[]'"),
                    ("insights", "text default '[]'"),
                    ("peer_benchmarks", "text default '{}'"),
                ):
                    if col not in existing_cols:
                        conn.execute(f"ALTER TABLE mandy_intel_profiles ADD COLUMN {col} {ddl_def}")
        else:
            from db.supabase import get_client
            self._sb = get_client()

    def _reset_sb(self) -> None:
        """Reset cached Supabase client after idle HTTP/2 disconnect on long background batches."""
        import db.supabase as sb_mod
        sb_mod._client = None
        self._sb = sb_mod.get_client()

    def _sb_call(self, fn):
        """Execute a Supabase call with 1 automatic reconnect retry on transient disconnects."""
        try:
            return fn(self._sb)
        except Exception as exc:
            msg = str(exc).lower()
            if any(k in msg for k in ("server disconnected", "connection", "broken pipe", "reset by peer", "remoteprotocol", "timeout")):
                self._reset_sb()
                return fn(self._sb)
            raise

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.sqlite_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _decode_row(self, table: str, row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if row is None:
            return None
        out = dict(row)
        for col in _JSON_COLS.get(table, set()):
            val = out.get(col)
            if isinstance(val, str):
                try:
                    out[col] = json.loads(val)
                except Exception:
                    pass
        if table == "mandy_intel_profiles" and "active_rfp" in out:
            out["active_rfp"] = bool(out["active_rfp"])
        return out

    def _encode_sqlite_row(self, table: str, row: Dict[str, Any]) -> Dict[str, Any]:
        out = dict(row)
        for col in _JSON_COLS.get(table, set()):
            if col in out and not isinstance(out[col], str):
                out[col] = json.dumps(out[col], default=str)
        if table == "mandy_intel_profiles" and "active_rfp" in out:
            out["active_rfp"] = 1 if out["active_rfp"] else 0
        return out

    # ── Generic Upserts ──────────────────────────────────────────────────────

    def upsert_institutions(self, rows: List[Dict[str, Any]]) -> int:
        if not rows:
            return 0
        now = _now_iso()
        if self.backend == "supabase":
            payload = []
            for r in rows:
                item = dict(r)
                item["updated_at"] = now
                payload.append(item)
            # Chunk into 200-row batches for PostgREST safety
            for i in range(0, len(payload), 200):
                chunk = payload[i : i + 200]
                self._sb_call(lambda sb, c=chunk: sb.table("mandy_institutions").upsert(c, on_conflict="id").execute())
            return len(payload)

        cols = [
            "id", "name", "normalized_name", "segment", "sub_segment",
            "ein", "cik", "dol_plan_num", "ppd_id", "city", "state", "website",
            "aum_usd", "aum_as_of_year", "opportunity_score", "score_breakdown",
            "enrichment_status", "source_name", "source_url", "raw_meta",
            "last_enriched_at", "created_at", "updated_at",
        ]
        placeholders = ",".join("?" for _ in cols)
        # Preserve higher enrichment_status and existing score on scout re-runs
        update_cols = [
            "name = excluded.name",
            "normalized_name = excluded.normalized_name",
            "segment = excluded.segment",
            "sub_segment = COALESCE(excluded.sub_segment, mandy_institutions.sub_segment)",
            "ein = COALESCE(excluded.ein, mandy_institutions.ein)",
            "cik = COALESCE(excluded.cik, mandy_institutions.cik)",
            "dol_plan_num = COALESCE(excluded.dol_plan_num, mandy_institutions.dol_plan_num)",
            "ppd_id = COALESCE(excluded.ppd_id, mandy_institutions.ppd_id)",
            "city = COALESCE(excluded.city, mandy_institutions.city)",
            "state = COALESCE(excluded.state, mandy_institutions.state)",
            "website = COALESCE(excluded.website, mandy_institutions.website)",
            "aum_usd = COALESCE(excluded.aum_usd, mandy_institutions.aum_usd)",
            "aum_as_of_year = COALESCE(excluded.aum_as_of_year, mandy_institutions.aum_as_of_year)",
            "opportunity_score = CASE WHEN excluded.opportunity_score > 0 THEN excluded.opportunity_score ELSE mandy_institutions.opportunity_score END",
            "score_breakdown = CASE WHEN excluded.score_breakdown != '[]' THEN excluded.score_breakdown ELSE mandy_institutions.score_breakdown END",
            "enrichment_status = CASE WHEN excluded.enrichment_status = 'enriched' THEN 'enriched' WHEN excluded.enrichment_status = 'filing_extracted' AND mandy_institutions.enrichment_status = 'discovered' THEN 'filing_extracted' ELSE mandy_institutions.enrichment_status END",
            "source_name = COALESCE(excluded.source_name, mandy_institutions.source_name)",
            "source_url = COALESCE(excluded.source_url, mandy_institutions.source_url)",
            "raw_meta = CASE WHEN excluded.raw_meta != '{}' THEN excluded.raw_meta ELSE mandy_institutions.raw_meta END",
            "last_enriched_at = COALESCE(excluded.last_enriched_at, mandy_institutions.last_enriched_at)",
            "updated_at = excluded.updated_at",
        ]
        sql = f"INSERT INTO mandy_institutions ({','.join(cols)}) VALUES ({placeholders}) ON CONFLICT(id) DO UPDATE SET {', '.join(update_cols)}"
        with self._conn() as conn:
            batch = []
            for r in rows:
                enc = self._encode_sqlite_row("mandy_institutions", r)
                enc.setdefault("created_at", now)
                enc["updated_at"] = now
                enc.setdefault("last_enriched_at", None)
                batch.append(tuple(enc.get(c) for c in cols))
            conn.executemany(sql, batch)
        return len(rows)

    def upsert_profile(self, row: Dict[str, Any]) -> None:
        now = _now_iso()
        if self.backend == "supabase":
            payload = dict(row)
            payload["updated_at"] = now
            self._sb_call(lambda sb: sb.table("mandy_intel_profiles").upsert(payload, on_conflict="institution_id").execute())
            return

        cols = [
            "institution_id", "current_ocio", "ocio_tenure_years", "ocio_source",
            "investment_consultant", "consultant_tenure_years", "consultant_source",
            "custodian", "incumbent_managers", "asset_allocation", "allocation_as_of",
            "total_fees_usd", "estimated_fee_bps", "funded_ratio_pct",
            "discount_rate_pct", "eroa_pct", "return_1yr_pct", "return_5yr_pct",
            "return_10yr_pct", "spending_rate_pct", "net_inv_yield_pct",
            "active_rfp", "dossier_summary", "citations",
            "historical_filings", "insights", "peer_benchmarks", "updated_at",
        ]
        enc = self._encode_sqlite_row("mandy_intel_profiles", row)
        enc["updated_at"] = now
        placeholders = ",".join("?" for _ in cols)
        updates = ", ".join(f"{c} = excluded.{c}" for c in cols if c != "institution_id")
        sql = f"INSERT INTO mandy_intel_profiles ({','.join(cols)}) VALUES ({placeholders}) ON CONFLICT(institution_id) DO UPDATE SET {updates}"
        with self._conn() as conn:
            conn.execute(sql, tuple(enc.get(c) for c in cols))

    def upsert_events(self, rows: List[Dict[str, Any]]) -> int:
        if not rows:
            return 0
        now = _now_iso()
        if self.backend == "supabase":
            payload = [dict(r, created_at=r.get("created_at") or now) for r in rows]
            for i in range(0, len(payload), 200):
                chunk = payload[i : i + 200]
                self._sb_call(lambda sb, c=chunk: sb.table("mandy_mandate_events").upsert(c, on_conflict="id").execute())
            return len(payload)

        cols = [
            "id", "institution_id", "institution_name", "event_type", "headline",
            "snippet", "source_publication", "source_url", "published_date",
            "entities_mentioned", "mandate_size_usd", "confidence", "created_at",
        ]
        placeholders = ",".join("?" for _ in cols)
        updates = ", ".join(f"{c} = COALESCE(excluded.{c}, mandy_mandate_events.{c})" for c in cols if c != "id")
        sql = f"INSERT INTO mandy_mandate_events ({','.join(cols)}) VALUES ({placeholders}) ON CONFLICT(id) DO UPDATE SET {updates}"
        with self._conn() as conn:
            batch = []
            for r in rows:
                enc = self._encode_sqlite_row("mandy_mandate_events", r)
                enc.setdefault("created_at", now)
                batch.append(tuple(enc.get(c) for c in cols))
            conn.executemany(sql, batch)
        return len(rows)

    def upsert_contacts(self, rows: List[Dict[str, Any]]) -> int:
        if not rows:
            return 0
        now = _now_iso()
        if self.backend == "supabase":
            payload = [dict(r, updated_at=now) for r in rows]
            for i in range(0, len(payload), 200):
                chunk = payload[i : i + 200]
                self._sb_call(lambda sb, c=chunk: sb.table("mandy_contacts").upsert(c, on_conflict="id").execute())
            return len(payload)

        cols = [
            "id", "institution_id", "full_name", "title", "role_category",
            "compensation_usd", "email", "linkedin_url", "source_name",
            "source_url", "as_of_year", "updated_at",
        ]
        placeholders = ",".join("?" for _ in cols)
        updates = ", ".join(f"{c} = COALESCE(excluded.{c}, mandy_contacts.{c})" for c in cols if c != "id")
        sql = f"INSERT INTO mandy_contacts ({','.join(cols)}) VALUES ({placeholders}) ON CONFLICT(id) DO UPDATE SET {updates}"
        with self._conn() as conn:
            batch = []
            for r in rows:
                enc = self._encode_sqlite_row("mandy_contacts", r)
                enc["updated_at"] = now
                batch.append(tuple(enc.get(c) for c in cols))
            conn.executemany(sql, batch)
        return len(rows)

    def log_run_start(self, run_id: str, agent_name: str, stage: str, params: Dict[str, Any]) -> None:
        now = _now_iso()
        row = {
            "id": run_id,
            "agent_name": agent_name,
            "stage": stage,
            "status": "running",
            "params": params,
            "items_processed": 0,
            "items_upserted": 0,
            "error_message": None,
            "started_at": now,
            "finished_at": None,
        }
        if self.backend == "supabase":
            self._sb.table("mandy_agent_runs").upsert(row, on_conflict="id").execute()
            return
        enc = self._encode_sqlite_row("mandy_agent_runs", row)
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO mandy_agent_runs
                   (id, agent_name, stage, status, params, items_processed, items_upserted, error_message, started_at, finished_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET status=excluded.status, started_at=excluded.started_at""",
                (
                    enc["id"], enc["agent_name"], enc["stage"], enc["status"], enc["params"],
                    0, 0, None, enc["started_at"], None,
                ),
            )

    def log_run_finish(
        self,
        run_id: str,
        status: str,
        items_processed: int = 0,
        items_upserted: int = 0,
        error_message: Optional[str] = None,
    ) -> None:
        now = _now_iso()
        if self.backend == "supabase":
            self._sb_call(lambda sb: sb.table("mandy_agent_runs").update({
                "status": status,
                "items_processed": items_processed,
                "items_upserted": items_upserted,
                "error_message": error_message,
                "finished_at": now,
            }).eq("id", run_id).execute())
            return
        with self._conn() as conn:
            conn.execute(
                """UPDATE mandy_agent_runs
                   SET status=?, items_processed=?, items_upserted=?, error_message=?, finished_at=?
                   WHERE id=?""",
                (status, items_processed, items_upserted, error_message, now, run_id),
            )

    # ── Read Queries ─────────────────────────────────────────────────────────

    def get_institution(self, institution_id: str) -> Optional[Dict[str, Any]]:
        if self.backend == "supabase":
            res = self._sb_call(lambda sb: sb.table("mandy_institutions").select("*").eq("id", institution_id).limit(1).execute())
            return res.data[0] if res.data else None
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM mandy_institutions WHERE id = ?", (institution_id,)).fetchone()
            return self._decode_row("mandy_institutions", dict(row)) if row else None

    def get_profile(self, institution_id: str) -> Optional[Dict[str, Any]]:
        if self.backend == "supabase":
            res = self._sb_call(lambda sb: sb.table("mandy_intel_profiles").select("*").eq("institution_id", institution_id).limit(1).execute())
            return res.data[0] if res.data else None
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM mandy_intel_profiles WHERE institution_id = ?", (institution_id,)).fetchone()
            return self._decode_row("mandy_intel_profiles", dict(row)) if row else None

    def get_contacts(self, institution_id: str) -> List[Dict[str, Any]]:
        if self.backend == "supabase":
            res = self._sb.table("mandy_contacts").select("*").eq("institution_id", institution_id).execute()
            return res.data or []
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM mandy_contacts WHERE institution_id = ? ORDER BY compensation_usd DESC NULLS LAST, full_name ASC",
                (institution_id,),
            ).fetchall()
            return [self._decode_row("mandy_contacts", dict(r)) for r in rows]

    def get_events(
        self,
        institution_id: Optional[str] = None,
        event_type: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        if self.backend == "supabase":
            q = self._sb.table("mandy_mandate_events").select("*")
            if institution_id:
                q = q.eq("institution_id", institution_id)
            if event_type:
                q = q.eq("event_type", event_type)
            res = q.order("published_date", desc=True).limit(limit).execute()
            return res.data or []

        clauses, params = [], []
        if institution_id:
            clauses.append("institution_id = ?")
            params.append(institution_id)
        if event_type:
            clauses.append("event_type = ?")
            params.append(event_type)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM mandy_mandate_events {where} ORDER BY published_date DESC, created_at DESC LIMIT ?",
                (*params, limit),
            ).fetchall()
            return [self._decode_row("mandy_mandate_events", dict(r)) for r in rows]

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
    ) -> Tuple[List[Dict[str, Any]], int]:
        if self.backend == "supabase":
            # Support provider/RFP filtering across mandy_intel_profiles with full parity
            matched_profile_ids: Optional[set] = None
            if ocio or consultant or has_rfp is True:
                all_profs = self._sb_select_all(
                    "mandy_intel_profiles",
                    "institution_id, current_ocio, investment_consultant, custodian, incumbent_managers, active_rfp",
                )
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

            # If free-text q is set, check both institution names AND enriched provider rosters
            q_profile_ids: List[str] = []
            if q:
                ql = q.lower()
                all_profs = self._sb_select_all(
                    "mandy_intel_profiles",
                    "institution_id, current_ocio, investment_consultant, custodian, incumbent_managers",
                )
                for p in all_profs:
                    blob = " ".join([
                        p.get("current_ocio") or "",
                        p.get("investment_consultant") or "",
                        p.get("custodian") or "",
                        json.dumps(p.get("incumbent_managers") or []),
                    ]).lower()
                    if ql in blob:
                        q_profile_ids.append(p["institution_id"])

            query = self._sb.table("mandy_institutions").select("*", count="exact")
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
            res = query.range(offset, offset + limit - 1).execute()
            items = res.data or []
            ids = [x["id"] for x in items]
            profs = {}
            if ids:
                pr = self._sb.table("mandy_intel_profiles").select("*").in_("institution_id", ids).execute()
                profs = {p["institution_id"]: p for p in (pr.data or [])}
            merged = []
            for inst in items:
                p = profs.get(inst["id"], {})
                merged.append({**inst, "profile": p if p else None})
            return merged, (res.count or len(merged))

        clauses, params = [], []
        if segment:
            clauses.append("i.segment = ?")
            params.append(segment)
        if sub_segment:
            clauses.append("i.sub_segment = ?")
            params.append(sub_segment)
        if state:
            clauses.append("UPPER(i.state) = ?")
            params.append(state.upper())
        if min_aum is not None:
            clauses.append("i.aum_usd >= ?")
            params.append(min_aum)
        if max_aum is not None:
            clauses.append("i.aum_usd <= ?")
            params.append(max_aum)
        if enrichment_status:
            clauses.append("i.enrichment_status = ?")
            params.append(enrichment_status)
        if ocio:
            clauses.append("LOWER(p.current_ocio) LIKE ?")
            params.append(f"%{ocio.lower()}%")
        if consultant:
            clauses.append("LOWER(p.investment_consultant) LIKE ?")
            params.append(f"%{consultant.lower()}%")
        if has_rfp is True:
            clauses.append("p.active_rfp = 1")
        if q:
            clauses.append("(LOWER(i.name) LIKE ? OR LOWER(COALESCE(p.current_ocio,'')) LIKE ? OR LOWER(COALESCE(p.investment_consultant,'')) LIKE ? OR LOWER(COALESCE(p.custodian,'')) LIKE ? OR LOWER(COALESCE(p.incumbent_managers,'')) LIKE ?)")
            like = f"%{q.lower()}%"
            params.extend([like, like, like, like, like])

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        order_map = {
            "aum_desc": "i.aum_usd DESC NULLS LAST",
            "aum_asc": "i.aum_usd ASC NULLS LAST",
            "score_desc": "i.opportunity_score DESC, i.aum_usd DESC",
            "name_asc": "i.name ASC",
        }
        order_sql = order_map.get(sort_by, "i.aum_usd DESC NULLS LAST")

        with self._conn() as conn:
            total = conn.execute(
                f"SELECT COUNT(*) FROM mandy_institutions i LEFT JOIN mandy_intel_profiles p ON p.institution_id = i.id {where}",
                params,
            ).fetchone()[0]
            rows = conn.execute(
                f"""SELECT i.*,
                           p.current_ocio, p.investment_consultant, p.custodian,
                           p.funded_ratio_pct, p.estimated_fee_bps, p.total_fees_usd,
                           p.active_rfp, p.asset_allocation, p.incumbent_managers,
                           p.dossier_summary, p.insights, p.historical_filings
                    FROM mandy_institutions i
                    LEFT JOIN mandy_intel_profiles p ON p.institution_id = i.id
                    {where}
                    ORDER BY {order_sql}
                    LIMIT ? OFFSET ?""",
                (*params, limit, offset),
            ).fetchall()

        results = []
        for r in rows:
            d = dict(r)
            inst = self._decode_row("mandy_institutions", {
                k: d[k] for k in [
                    "id", "name", "normalized_name", "segment", "sub_segment",
                    "ein", "cik", "dol_plan_num", "ppd_id", "city", "state", "website",
                    "aum_usd", "aum_as_of_year", "opportunity_score", "score_breakdown",
                    "enrichment_status", "source_name", "source_url", "raw_meta",
                    "last_enriched_at", "created_at", "updated_at",
                ]
            })
            prof = self._decode_row("mandy_intel_profiles", {
                "current_ocio": d.get("current_ocio"),
                "investment_consultant": d.get("investment_consultant"),
                "custodian": d.get("custodian"),
                "funded_ratio_pct": d.get("funded_ratio_pct"),
                "estimated_fee_bps": d.get("estimated_fee_bps"),
                "total_fees_usd": d.get("total_fees_usd"),
                "active_rfp": d.get("active_rfp"),
                "asset_allocation": d.get("asset_allocation"),
                "incumbent_managers": d.get("incumbent_managers"),
                "dossier_summary": d.get("dossier_summary"),
                "insights": d.get("insights"),
                "historical_filings": d.get("historical_filings"),
            })
            inst["profile"] = prof if any(v for k, v in prof.items() if k != "active_rfp") or prof.get("active_rfp") else None
            results.append(inst)
        return results, total

    def list_runs(self, limit: int = 30) -> List[Dict[str, Any]]:
        if self.backend == "supabase":
            res = self._sb.table("mandy_agent_runs").select("*").order("started_at", desc=True).limit(limit).execute()
            return res.data or []
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM mandy_agent_runs ORDER BY started_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [self._decode_row("mandy_agent_runs", dict(r)) for r in rows]

    def _sb_select_all(self, table: str, columns: str, page_size: int = 1000) -> List[Dict[str, Any]]:
        """Paginate Supabase PostgREST selects past the default 1,000-row API cap."""
        out: List[Dict[str, Any]] = []
        start = 0
        while True:
            res = self._sb_call(lambda sb, s=start: sb.table(table).select(columns).range(s, s + page_size - 1).execute())
            batch = res.data or []
            out.extend(batch)
            if len(batch) < page_size:
                break
            start += page_size
        return out

    def get_summary(self) -> Dict[str, Any]:
        if self.backend == "supabase":
            inst = self._sb_select_all("mandy_institutions", "segment, aum_usd, enrichment_status")
            profs = self._sb_select_all("mandy_intel_profiles", "current_ocio, investment_consultant, active_rfp")
            events = self._sb_select_all("mandy_mandate_events", "event_type")
            contacts = self._sb_select_all("mandy_contacts", "id")
            by_seg: Dict[str, Dict[str, Any]] = {}
            for r in inst:
                s = r["segment"]
                b = by_seg.setdefault(s, {"count": 0, "total_aum_usd": 0.0, "enriched": 0})
                b["count"] += 1
                b["total_aum_usd"] += float(r.get("aum_usd") or 0)
                if r.get("enrichment_status") == "enriched":
                    b["enriched"] += 1
            ocio_counts: Dict[str, int] = {}
            cons_counts: Dict[str, int] = {}
            rfp_count = 0
            for p in profs:
                if p.get("current_ocio"):
                    ocio_counts[p["current_ocio"]] = ocio_counts.get(p["current_ocio"], 0) + 1
                if p.get("investment_consultant"):
                    cons_counts[p["investment_consultant"]] = cons_counts.get(p["investment_consultant"], 0) + 1
                if p.get("active_rfp"):
                    rfp_count += 1
            return {
                "backend": self.backend,
                "total_institutions": len(inst),
                "total_aum_usd": round(sum(float(r.get("aum_usd") or 0) for r in inst), 2),
                "enriched_count": sum(1 for r in inst if r.get("enrichment_status") == "enriched"),
                "active_rfp_count": rfp_count,
                "total_events": len(events),
                "total_contacts": len(contacts),
                "by_segment": by_seg,
                "top_ocios": [[k, v] for k, v in sorted(ocio_counts.items(), key=lambda x: -x[1])[:15]],
                "top_consultants": [[k, v] for k, v in sorted(cons_counts.items(), key=lambda x: -x[1])[:15]],
            }

        with self._conn() as conn:
            seg_rows = conn.execute(
                """SELECT segment,
                          COUNT(*) AS cnt,
                          COALESCE(SUM(aum_usd), 0) AS total_aum,
                          SUM(CASE WHEN enrichment_status = 'enriched' THEN 1 ELSE 0 END) AS enriched
                   FROM mandy_institutions
                   GROUP BY segment"""
            ).fetchall()
            ocio_rows = conn.execute(
                """SELECT current_ocio, COUNT(*) AS cnt
                   FROM mandy_intel_profiles
                   WHERE current_ocio IS NOT NULL AND current_ocio != ''
                   GROUP BY current_ocio ORDER BY cnt DESC LIMIT 15"""
            ).fetchall()
            cons_rows = conn.execute(
                """SELECT investment_consultant, COUNT(*) AS cnt
                   FROM mandy_intel_profiles
                   WHERE investment_consultant IS NOT NULL AND investment_consultant != ''
                   GROUP BY investment_consultant ORDER BY cnt DESC LIMIT 15"""
            ).fetchall()
            rfp_count = conn.execute("SELECT COUNT(*) FROM mandy_intel_profiles WHERE active_rfp = 1").fetchone()[0]
            event_count = conn.execute("SELECT COUNT(*) FROM mandy_mandate_events").fetchone()[0]
            contact_count = conn.execute("SELECT COUNT(*) FROM mandy_contacts").fetchone()[0]

        by_seg = {
            r["segment"]: {
                "count": r["cnt"],
                "total_aum_usd": round(float(r["total_aum"]), 2),
                "enriched": r["enriched"],
            }
            for r in seg_rows
        }
        return {
            "backend": self.backend,
            "total_institutions": sum(v["count"] for v in by_seg.values()),
            "total_aum_usd": round(sum(v["total_aum_usd"] for v in by_seg.values()), 2),
            "enriched_count": sum(v["enriched"] for v in by_seg.values()),
            "active_rfp_count": rfp_count,
            "total_events": event_count,
            "total_contacts": contact_count,
            "by_segment": by_seg,
            "top_ocios": [[r["current_ocio"], r["cnt"]] for r in ocio_rows],
            "top_consultants": [[r["investment_consultant"], r["cnt"]] for r in cons_rows],
        }

    def get_competitors(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Reverse-index enriched profiles by service provider (OCIO, Consultant, Manager, Custodian)."""
        if self.backend == "supabase":
            insts = self._sb_select_all("mandy_institutions", "id, name, segment, sub_segment, state, aum_usd, opportunity_score")
            profs = self._sb_select_all("mandy_intel_profiles", "institution_id, current_ocio, investment_consultant, custodian, incumbent_managers, estimated_fee_bps")
            inst_map = {r["id"]: r for r in insts}
            rows = [(inst_map[p["institution_id"]], p) for p in profs if p["institution_id"] in inst_map]
        else:
            with self._conn() as conn:
                raw_rows = conn.execute(
                    """SELECT i.id, i.name, i.segment, i.sub_segment, i.state, i.aum_usd, i.opportunity_score,
                              p.current_ocio, p.investment_consultant, p.custodian, p.incumbent_managers, p.estimated_fee_bps
                       FROM mandy_intel_profiles p
                       JOIN mandy_institutions i ON i.id = p.institution_id"""
                ).fetchall()
            rows = []
            for r in raw_rows:
                d = dict(r)
                prof = self._decode_row("mandy_intel_profiles", {
                    "current_ocio": d["current_ocio"],
                    "investment_consultant": d["investment_consultant"],
                    "custodian": d["custodian"],
                    "incumbent_managers": d["incumbent_managers"],
                    "estimated_fee_bps": d["estimated_fee_bps"],
                })
                rows.append((d, prof))

        agg: Dict[str, Dict[str, Any]] = {}

        def _record(firm: str, role: str, inst: Dict[str, Any], fee_usd: Optional[float] = None, codes: Optional[List[str]] = None):
            firm = (firm or "").strip()
            if not firm:
                return
            entry = agg.setdefault(firm, {
                "name": firm,
                "roles": set(),
                "mandate_ids": set(),
                "total_aum_usd": 0.0,
                "total_fees_usd": 0.0,
                "segments": {},
                "clients": [],
            })
            entry["roles"].add(role)
            iid = inst["id"]
            if iid not in entry["mandate_ids"]:
                entry["mandate_ids"].add(iid)
                aum = float(inst.get("aum_usd") or 0.0)
                entry["total_aum_usd"] += aum
                seg = inst.get("segment") or "unknown"
                entry["segments"][seg] = entry["segments"].get(seg, 0) + 1
                entry["clients"].append({
                    "id": iid,
                    "name": inst["name"],
                    "segment": seg,
                    "sub_segment": inst.get("sub_segment"),
                    "state": inst.get("state"),
                    "aum_usd": aum,
                    "role": role,
                    "fee_usd": fee_usd,
                    "service_codes": codes or [],
                    "opportunity_score": inst.get("opportunity_score") or 0,
                })
            elif fee_usd:
                # Attach fee if earlier mention had None
                for c in entry["clients"]:
                    if c["id"] == iid and not c.get("fee_usd"):
                        c["fee_usd"] = fee_usd
            if fee_usd and fee_usd > 0:
                entry["total_fees_usd"] += float(fee_usd)

        for inst, prof in rows:
            if prof.get("current_ocio"):
                _record(prof["current_ocio"], "ocio", inst)
            if prof.get("investment_consultant"):
                _record(prof["investment_consultant"], "consultant", inst)
            if prof.get("custodian"):
                _record(prof["custodian"], "custodian", inst)
            for m in (prof.get("incumbent_managers") or []):
                _record(
                    m.get("name") or m.get("raw_name") or "",
                    m.get("role") or "manager",
                    inst,
                    fee_usd=m.get("fee_usd"),
                    codes=m.get("service_codes"),
                )

        out = []
        for entry in agg.values():
            clients = sorted(entry["clients"], key=lambda x: -(x.get("aum_usd") or 0.0))
            out.append({
                "name": entry["name"],
                "roles": sorted(entry["roles"]),
                "mandate_count": len(entry["mandate_ids"]),
                "total_aum_usd": round(entry["total_aum_usd"], 2),
                "total_fees_usd": round(entry["total_fees_usd"], 2),
                "segments": entry["segments"],
                "clients": clients,
            })

        out.sort(key=lambda x: (-x["mandate_count"], -x["total_aum_usd"]))
        return out[:limit]

    def get_all_enriched_pairs(self) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
        """Return (institution, profile) pairs for all institutions that have a profile."""
        if self.backend == "supabase":
            insts = self._sb_select_all("mandy_institutions", "*")
            profs = self._sb_select_all("mandy_intel_profiles", "*")
            imap = {r["id"]: r for r in insts}
            return [(imap[p["institution_id"]], p) for p in profs if p["institution_id"] in imap]
        with self._conn() as conn:
            p_rows = conn.execute("SELECT * FROM mandy_intel_profiles").fetchall()
            i_rows = conn.execute("SELECT * FROM mandy_institutions").fetchall()
        imap = {r["id"]: self._decode_row("mandy_institutions", dict(r)) for r in i_rows}
        pairs: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
        for pr in p_rows:
            p = self._decode_row("mandy_intel_profiles", dict(pr))
            iid = p["institution_id"]
            if iid in imap:
                pairs.append((imap[iid], p))
        return pairs

    def get_insights(
        self,
        category: Optional[str] = None,
        severity: Optional[str] = None,
        segment: Optional[str] = None,
        limit: int = 120,
    ) -> Dict[str, Any]:
        """Return cross-sectional peer benchmarks and ranked actionable insights across all enriched prospects."""
        pairs = self.get_all_enriched_pairs()
        sev_rank = {"high": 0, "medium": 1, "info": 2}
        items: List[Dict[str, Any]] = []
        benchmarks_by_seg: Dict[str, Dict[str, Any]] = {}
        counts_by_cat: Dict[str, int] = {}

        for inst, prof in pairs:
            seg = inst.get("segment") or "unknown"
            pb = prof.get("peer_benchmarks") or {}
            if pb and seg not in benchmarks_by_seg:
                benchmarks_by_seg[seg] = pb
            if segment and seg != segment:
                continue
            for ins in (prof.get("insights") or []):
                cat = ins.get("category") or "general"
                counts_by_cat[cat] = counts_by_cat.get(cat, 0) + 1
                if category and cat != category:
                    continue
                if severity and ins.get("severity") != severity:
                    continue
                items.append({
                    **ins,
                    "institution_id": inst["id"],
                    "institution_name": inst["name"],
                    "segment": seg,
                    "sub_segment": inst.get("sub_segment"),
                    "state": inst.get("state"),
                    "aum_usd": inst.get("aum_usd"),
                    "opportunity_score": inst.get("opportunity_score") or 0,
                    "current_ocio": prof.get("current_ocio"),
                    "investment_consultant": prof.get("investment_consultant"),
                    "years_of_history": len(prof.get("historical_filings") or []),
                })

        items.sort(key=lambda x: (sev_rank.get(x.get("severity") or "info", 2), -(x.get("aum_usd") or 0)))
        return {
            "total_insights": len(items),
            "counts_by_category": counts_by_cat,
            "peer_benchmarks": benchmarks_by_seg,
            "items": items[:limit],
        }

    def find_institution_by_name_match(self, text: str) -> Optional[Dict[str, Any]]:
        """Match a trade press headline or mention against the institution registry."""
        if not text:
            return None
        low = text.lower()
        # Only query sqlite directly for fast substring lookup; on supabase load minimal list
        if self.backend == "sqlite":
            with self._conn() as conn:
                rows = conn.execute(
                    "SELECT id, name, normalized_name, segment, aum_usd FROM mandy_institutions ORDER BY aum_usd DESC"
                ).fetchall()
        else:
            rows = self._sb_select_all("mandy_institutions", "id, name, normalized_name, segment, aum_usd")

        generic_names = {
            "foundation", "endowment", "retirement", "pension", "hospital",
            "health", "insurance", "trust", "university", "college",
            "community foundation", "health system", "medical center",
            "pension plan", "pension fund", "retirement system",
        }
        best = None
        best_len = 0
        for r in rows:
            name = r["name"]
            norm = r["normalized_name"]
            # Require distinctive name (>= 10 chars and not a generic single/two-word institutional noun)
            if len(norm) < 10 or norm in generic_names:
                continue
            if norm in low or name.lower() in low:
                if len(norm) > best_len:
                    best = dict(r)
                    best_len = len(norm)
        return best
