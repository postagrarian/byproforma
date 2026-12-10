from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

_JSON_COLS = {
    "mandy_institutions": {"score_breakdown", "raw_meta"},
    "mandy_intel_profiles": {
        "incumbent_managers",
        "asset_allocation",
        "citations",
        "historical_filings",
        "insights",
        "peer_benchmarks",
    },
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

_INST_COLS = [
    "id", "name", "normalized_name", "segment", "sub_segment",
    "ein", "cik", "dol_plan_num", "ppd_id", "city", "state", "website",
    "aum_usd", "aum_as_of_year", "opportunity_score", "score_breakdown",
    "enrichment_status", "source_name", "source_url", "raw_meta",
    "last_enriched_at", "created_at", "updated_at",
]

_PROFILE_COLS = [
    "institution_id", "current_ocio", "ocio_tenure_years", "ocio_source",
    "investment_consultant", "consultant_tenure_years", "consultant_source",
    "custodian", "incumbent_managers", "asset_allocation", "allocation_as_of",
    "total_fees_usd", "estimated_fee_bps", "funded_ratio_pct",
    "discount_rate_pct", "eroa_pct", "return_1yr_pct", "return_5yr_pct",
    "return_10yr_pct", "spending_rate_pct", "net_inv_yield_pct",
    "active_rfp", "dossier_summary", "citations",
    "historical_filings", "insights", "peer_benchmarks", "updated_at",
]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class SqliteBackend:
    """Thread-safe local SQLite backend with WAL mode and batch operations."""

    def __init__(self, sqlite_path: Path):
        self.sqlite_path = sqlite_path
        self.sqlite_path.parent.mkdir(parents=True, exist_ok=True)
        with self.conn() as c:
            c.executescript(_SQLITE_DDL)
            existing_cols = {
                row["name"]
                for row in c.execute("PRAGMA table_info(mandy_intel_profiles)").fetchall()
            }
            for col, ddl_def in (
                ("historical_filings", "text default '[]'"),
                ("insights", "text default '[]'"),
                ("peer_benchmarks", "text default '{}'"),
            ):
                if col not in existing_cols:
                    c.execute(f"ALTER TABLE mandy_intel_profiles ADD COLUMN {col} {ddl_def}")

    @contextmanager
    def conn(self) -> Iterator[sqlite3.Connection]:
        c = sqlite3.connect(str(self.sqlite_path), timeout=30.0, check_same_thread=False)
        c.row_factory = sqlite3.Row
        try:
            c.execute("PRAGMA journal_mode=WAL;")
            c.execute("PRAGMA foreign_keys=ON;")
            with c:
                yield c
        finally:
            c.close()

    @staticmethod
    def decode_row(table: str, row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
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

    @staticmethod
    def encode_row(table: str, row: Dict[str, Any]) -> Dict[str, Any]:
        out = dict(row)
        for col in _JSON_COLS.get(table, set()):
            if col in out and not isinstance(out[col], str):
                out[col] = json.dumps(out[col], default=str)
        if table == "mandy_intel_profiles" and "active_rfp" in out:
            out["active_rfp"] = 1 if out["active_rfp"] else 0
        return out

    def upsert_institutions(self, rows: List[Dict[str, Any]]) -> int:
        if not rows:
            return 0
        now = _now_iso()
        placeholders = ",".join("?" for _ in _INST_COLS)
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
        sql = f"INSERT INTO mandy_institutions ({','.join(_INST_COLS)}) VALUES ({placeholders}) ON CONFLICT(id) DO UPDATE SET {', '.join(update_cols)}"
        batch = []
        for r in rows:
            enc = self.encode_row("mandy_institutions", r)
            enc.setdefault("created_at", now)
            enc["updated_at"] = now
            enc.setdefault("last_enriched_at", None)
            batch.append(tuple(enc.get(c) for c in _INST_COLS))
        with self.conn() as c:
            c.executemany(sql, batch)
        return len(rows)

    def upsert_profiles(self, rows: List[Dict[str, Any]]) -> int:
        if not rows:
            return 0
        now = _now_iso()
        placeholders = ",".join("?" for _ in _PROFILE_COLS)
        updates = ", ".join(f"{c} = excluded.{c}" for c in _PROFILE_COLS if c != "institution_id")
        sql = f"INSERT INTO mandy_intel_profiles ({','.join(_PROFILE_COLS)}) VALUES ({placeholders}) ON CONFLICT(institution_id) DO UPDATE SET {updates}"
        batch = []
        for row in rows:
            enc = self.encode_row("mandy_intel_profiles", row)
            enc["updated_at"] = now
            batch.append(tuple(enc.get(c) for c in _PROFILE_COLS))
        with self.conn() as c:
            c.executemany(sql, batch)
        return len(rows)

    def upsert_events(self, rows: List[Dict[str, Any]]) -> int:
        if not rows:
            return 0
        now = _now_iso()
        cols = [
            "id", "institution_id", "institution_name", "event_type", "headline",
            "snippet", "source_publication", "source_url", "published_date",
            "entities_mentioned", "mandate_size_usd", "confidence", "created_at",
        ]
        placeholders = ",".join("?" for _ in cols)
        updates = ", ".join(f"{c} = COALESCE(excluded.{c}, mandy_mandate_events.{c})" for c in cols if c != "id")
        sql = f"INSERT INTO mandy_mandate_events ({','.join(cols)}) VALUES ({placeholders}) ON CONFLICT(id) DO UPDATE SET {updates}"
        batch = []
        for r in rows:
            enc = self.encode_row("mandy_mandate_events", r)
            enc.setdefault("created_at", now)
            batch.append(tuple(enc.get(c) for c in cols))
        with self.conn() as c:
            c.executemany(sql, batch)
        return len(rows)

    def upsert_contacts(self, rows: List[Dict[str, Any]]) -> int:
        if not rows:
            return 0
        now = _now_iso()
        cols = [
            "id", "institution_id", "full_name", "title", "role_category",
            "compensation_usd", "email", "linkedin_url", "source_name",
            "source_url", "as_of_year", "updated_at",
        ]
        placeholders = ",".join("?" for _ in cols)
        updates = ", ".join(f"{c} = COALESCE(excluded.{c}, mandy_contacts.{c})" for c in cols if c != "id")
        sql = f"INSERT INTO mandy_contacts ({','.join(cols)}) VALUES ({placeholders}) ON CONFLICT(id) DO UPDATE SET {updates}"
        batch = []
        for r in rows:
            enc = self.encode_row("mandy_contacts", r)
            enc["updated_at"] = now
            batch.append(tuple(enc.get(c) for c in cols))
        with self.conn() as c:
            c.executemany(sql, batch)
        return len(rows)

    def log_run_start(self, run_id: str, agent_name: str, stage: str, params: Dict[str, Any]) -> None:
        row = {
            "id": run_id,
            "agent_name": agent_name,
            "stage": stage,
            "status": "running",
            "params": params,
            "started_at": _now_iso(),
        }
        enc = self.encode_row("mandy_agent_runs", row)
        with self.conn() as c:
            c.execute(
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
        with self.conn() as c:
            c.execute(
                """UPDATE mandy_agent_runs
                   SET status=?, items_processed=?, items_upserted=?, error_message=?, finished_at=?
                   WHERE id=?""",
                (status, items_processed, items_upserted, error_message, _now_iso(), run_id),
            )

    def get_institution(self, institution_id: str) -> Optional[Dict[str, Any]]:
        with self.conn() as c:
            row = c.execute("SELECT * FROM mandy_institutions WHERE id = ?", (institution_id,)).fetchone()
            return self.decode_row("mandy_institutions", dict(row)) if row else None

    def get_institutions_by_ids(self, institution_ids: List[str]) -> List[Dict[str, Any]]:
        if not institution_ids:
            return []
        placeholders = ",".join("?" for _ in institution_ids)
        with self.conn() as c:
            rows = c.execute(
                f"SELECT * FROM mandy_institutions WHERE id IN ({placeholders})",
                institution_ids,
            ).fetchall()
        by_id = {r["id"]: self.decode_row("mandy_institutions", dict(r)) for r in rows}
        return [by_id[iid] for iid in institution_ids if iid in by_id]

    def get_profile(self, institution_id: str) -> Optional[Dict[str, Any]]:
        with self.conn() as c:
            row = c.execute(
                "SELECT * FROM mandy_intel_profiles WHERE institution_id = ?", (institution_id,)
            ).fetchone()
            return self.decode_row("mandy_intel_profiles", dict(row)) if row else None

    def get_profiles_map(self, institution_ids: List[str]) -> Dict[str, Dict[str, Any]]:
        if not institution_ids:
            return {}
        placeholders = ",".join("?" for _ in institution_ids)
        with self.conn() as c:
            rows = c.execute(
                f"SELECT * FROM mandy_intel_profiles WHERE institution_id IN ({placeholders})",
                institution_ids,
            ).fetchall()
        return {
            r["institution_id"]: self.decode_row("mandy_intel_profiles", dict(r))
            for r in rows
        }

    def get_contacts(self, institution_id: str) -> List[Dict[str, Any]]:
        with self.conn() as c:
            rows = c.execute(
                "SELECT * FROM mandy_contacts WHERE institution_id = ? ORDER BY compensation_usd DESC NULLS LAST, full_name ASC",
                (institution_id,),
            ).fetchall()
        return [self.decode_row("mandy_contacts", dict(r)) for r in rows]

    def get_events(
        self,
        institution_id: Optional[str] = None,
        event_type: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        clauses, params = [], []
        if institution_id:
            clauses.append("institution_id = ?")
            params.append(institution_id)
        if event_type:
            clauses.append("event_type = ?")
            params.append(event_type)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.conn() as c:
            rows = c.execute(
                f"SELECT * FROM mandy_mandate_events {where} ORDER BY published_date DESC, created_at DESC LIMIT ?",
                (*params, limit),
            ).fetchall()
        return [self.decode_row("mandy_mandate_events", dict(r)) for r in rows]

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
            clauses.append(
                "(LOWER(i.name) LIKE ? OR LOWER(COALESCE(p.current_ocio,'')) LIKE ? OR LOWER(COALESCE(p.investment_consultant,'')) LIKE ? OR LOWER(COALESCE(p.custodian,'')) LIKE ? OR LOWER(COALESCE(p.incumbent_managers,'')) LIKE ?)"
            )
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

        with self.conn() as c:
            total = c.execute(
                f"SELECT COUNT(*) FROM mandy_institutions i LEFT JOIN mandy_intel_profiles p ON p.institution_id = i.id {where}",
                params,
            ).fetchone()[0]
            rows = c.execute(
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
            inst = self.decode_row("mandy_institutions", {k: d[k] for k in _INST_COLS})
            prof = self.decode_row(
                "mandy_intel_profiles",
                {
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
                },
            )
            inst["profile"] = (
                prof if any(v for k, v in prof.items() if k != "active_rfp") or prof.get("active_rfp") else None
            )
            results.append(inst)
        return results, total

    def list_runs(self, limit: int = 30) -> List[Dict[str, Any]]:
        with self.conn() as c:
            rows = c.execute(
                "SELECT * FROM mandy_agent_runs ORDER BY started_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self.decode_row("mandy_agent_runs", dict(r)) for r in rows]

    def get_summary(self) -> Dict[str, Any]:
        with self.conn() as c:
            seg_rows = c.execute(
                """SELECT segment,
                          COUNT(*) AS cnt,
                          COALESCE(SUM(aum_usd), 0) AS total_aum,
                          SUM(CASE WHEN enrichment_status = 'enriched' THEN 1 ELSE 0 END) AS enriched
                   FROM mandy_institutions
                   GROUP BY segment"""
            ).fetchall()
            ocio_rows = c.execute(
                """SELECT current_ocio, COUNT(*) AS cnt
                   FROM mandy_intel_profiles
                   WHERE current_ocio IS NOT NULL AND current_ocio != ''
                   GROUP BY current_ocio ORDER BY cnt DESC LIMIT 15"""
            ).fetchall()
            cons_rows = c.execute(
                """SELECT investment_consultant, COUNT(*) AS cnt
                   FROM mandy_intel_profiles
                   WHERE investment_consultant IS NOT NULL AND investment_consultant != ''
                   GROUP BY investment_consultant ORDER BY cnt DESC LIMIT 15"""
            ).fetchall()
            rfp_count = c.execute("SELECT COUNT(*) FROM mandy_intel_profiles WHERE active_rfp = 1").fetchone()[0]
            event_count = c.execute("SELECT COUNT(*) FROM mandy_mandate_events").fetchone()[0]
            contact_count = c.execute("SELECT COUNT(*) FROM mandy_contacts").fetchone()[0]

        by_seg = {
            r["segment"]: {
                "count": r["cnt"],
                "total_aum_usd": round(float(r["total_aum"]), 2),
                "enriched": r["enriched"],
            }
            for r in seg_rows
        }
        return {
            "backend": "sqlite",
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

    def get_competitor_rows(self) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
        with self.conn() as c:
            raw_rows = c.execute(
                """SELECT i.id, i.name, i.segment, i.sub_segment, i.state, i.aum_usd, i.aum_as_of_year, i.opportunity_score,
                          p.current_ocio, p.investment_consultant, p.custodian, p.incumbent_managers,
                          p.estimated_fee_bps, p.total_fees_usd,
                          p.return_1yr_pct, p.return_5yr_pct, p.return_10yr_pct, p.net_inv_yield_pct,
                          p.historical_filings
                   FROM mandy_intel_profiles p
                   JOIN mandy_institutions i ON i.id = p.institution_id"""
            ).fetchall()
        rows: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
        for r in raw_rows:
            d = dict(r)
            prof = self.decode_row(
                "mandy_intel_profiles",
                {
                    "current_ocio": d["current_ocio"],
                    "investment_consultant": d["investment_consultant"],
                    "custodian": d["custodian"],
                    "incumbent_managers": d["incumbent_managers"],
                    "estimated_fee_bps": d["estimated_fee_bps"],
                    "total_fees_usd": d["total_fees_usd"],
                    "return_1yr_pct": d["return_1yr_pct"],
                    "return_5yr_pct": d["return_5yr_pct"],
                    "return_10yr_pct": d["return_10yr_pct"],
                    "net_inv_yield_pct": d["net_inv_yield_pct"],
                    "historical_filings": d["historical_filings"],
                },
            )
            rows.append((d, prof))
        return rows

    def get_report_pdfs_rows(self) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
        with self.conn() as c:
            raw_rows = c.execute(
                """SELECT i.id, i.name, i.segment, i.sub_segment, i.state, i.aum_usd, i.last_enriched_at,
                          p.current_ocio, p.investment_consultant, p.citations, p.updated_at
                   FROM mandy_intel_profiles p
                   JOIN mandy_institutions i ON i.id = p.institution_id"""
            ).fetchall()
        rows: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
        for r in raw_rows:
            d = dict(r)
            prof = self.decode_row(
                "mandy_intel_profiles",
                {
                    "current_ocio": d["current_ocio"],
                    "investment_consultant": d["investment_consultant"],
                    "citations": d["citations"],
                    "updated_at": d["updated_at"],
                },
            )
            rows.append((d, prof))
        return rows

    def get_all_enriched_pairs(self) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
        with self.conn() as c:
            p_rows = c.execute("SELECT * FROM mandy_intel_profiles").fetchall()
            i_rows = c.execute("SELECT * FROM mandy_institutions").fetchall()
        imap = {r["id"]: self.decode_row("mandy_institutions", dict(r)) for r in i_rows}
        pairs: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
        for pr in p_rows:
            p = self.decode_row("mandy_intel_profiles", dict(pr))
            iid = p["institution_id"]
            if iid in imap:
                pairs.append((imap[iid], p))
        return pairs

    def get_name_index_rows(self) -> List[Dict[str, Any]]:
        with self.conn() as c:
            rows = c.execute(
                "SELECT id, name, normalized_name, segment, aum_usd FROM mandy_institutions ORDER BY aum_usd DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def get_bundle_index_rows(self) -> List[Dict[str, Any]]:
        with self.conn() as c:
            rows = c.execute(
                """SELECT id, name, normalized_name, segment, sub_segment, ein, cik, dol_plan_num,
                          city, state, website, aum_usd, aum_as_of_year, opportunity_score,
                          enrichment_status, raw_meta
                   FROM mandy_institutions
                   ORDER BY aum_usd DESC NULLS LAST"""
            ).fetchall()
        return [self.decode_row("mandy_institutions", dict(r)) for r in rows]
