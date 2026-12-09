from __future__ import annotations

from typing import Any, Dict, List

from services.mandy.base import BaseAgent
from services.mandy.models import InstitutionRecord, MAX_AUM_USD, MIN_AUM_USD, stable_id
from services.mandy.utils import clean_org_name, safe_float, safe_int


class PublicDBScoutAgent(BaseAgent):
    """
    Discovers US State, County, Municipal, Police/Fire & Teacher Defined Benefit pension
    plans in [$250M, $5B] via the Boston College CRR Public Plans Data JSON API.
    Also captures consultant, funded ratio, asset allocation & fee fields in raw_meta.
    """

    agent_name = "PublicDBScoutAgent"
    stage = "scout"

    PPD_VARS = [
        "PlanName",
        "PlanFullName",
        "StateAbbrev",
        "AdministeringGovt",
        "PlanType",
        "fy",
        "MktAssets_net",
        "ActFundedRatio_GASB",
        "InvestmentReturnAssumption_GASB",
        "InvestmentConsultantName",
        "InvestmentReturn_1yr",
        "InvestmentReturn_5yr",
        "InvestmentReturn_10yr",
        "EQTotal_Actl",
        "FITotal_Actl",
        "PETotal_Actl",
        "Hedge_Actl",
        "PrivateDebt_Actl",
        "COMDTotal_Actl",
        "RECore_Actl",
        "REIT_Actl",
        "REMisc_Actl",
        "CashTotal_Actl",
        "AltMiscTotal_Actl",
        "EQTotal_Fee",
        "FITotal_Fee",
        "PETotal_Fee",
        "AltMiscTotal_Fee",
        "CashTotal_Fee",
    ]

    @staticmethod
    def _classify_public_db(name: str, admin_govt: Any) -> str:
        u = (name or "").upper()
        if any(k in u for k in ("POLICE", "FIRE", "SAFETY", "TROOPER", "PATROL")):
            return "police_fire_db"
        if any(k in u for k in ("TEACHER", "SCHOOL", "EDUCAT", "UNIVERSITY")):
            return "teacher_school_db"
        if str(admin_govt) == "0" or any(k in u for k in ("STATE ", "COMMONWEALTH")):
            return "state_db"
        return "municipal_county_db"

    def run(
        self,
        min_aum: float = MIN_AUM_USD,
        max_aum: float = MAX_AUM_USD,
        fy_start: int = 2016,
        fy_end: int = 2025,
    ) -> Dict[str, Any]:
        url = "https://publicplansdata.org/api/"
        params = {
            "q": "QVariables",
            "variables": ",".join(self.PPD_VARS),
            "filterfystart": str(fy_start),
            "filterfyend": str(fy_end),
            "format": "json",
        }
        resp = self.http.get(url, params=params, timeout=60)
        resp.raise_for_status()
        payload = resp.json()
        if not isinstance(payload, list) or len(payload) < 2:
            return {"processed": 0, "upserted": 0}

        rows = payload[1:]
        latest_by_plan: Dict[str, Dict[str, Any]] = {}
        aux_by_plan: Dict[str, Dict[str, Any]] = {}
        history_by_plan: Dict[str, Dict[int, Dict[str, Any]]] = {}

        for r in rows:
            plan_key = (r.get("PlanName") or r.get("PlanFullName") or "").strip()
            if not plan_key:
                continue
            fy = safe_int(r.get("fy")) or 0
            mkt_k = safe_float(r.get("MktAssets_net"))

            if fy >= fy_start:
                snap = history_by_plan.setdefault(plan_key, {}).setdefault(fy, {"year": fy, "source": f"PPD FY{fy}"})
                if mkt_k is not None:
                    snap["aum_usd"] = round(mkt_k * 1000.0, 2)
                fnd = safe_float(r.get("ActFundedRatio_GASB"))
                if fnd is not None:
                    snap["funded_ratio_pct"] = round(fnd * 100.0 if fnd <= 3.0 else fnd, 2)
                r1 = safe_float(r.get("InvestmentReturn_1yr"))
                if r1 is not None:
                    snap["return_pct"] = round(r1 * 100.0 if abs(r1) <= 1.0 else r1, 2)
                disc = safe_float(r.get("InvestmentReturnAssumption_GASB"))
                if disc is not None:
                    snap["discount_rate_pct"] = round(disc * 100.0 if disc <= 0.5 else disc, 2)
                cons = (r.get("InvestmentConsultantName") or "").strip()
                if cons and not cons.startswith("#") and cons.lower() not in ("none", "n/a", "internal", "self", "other", "unknown", "#ref!", "#n/a"):
                    snap["consultant_raw"] = cons
                fee_parts = [safe_float(r.get(k)) for k in ("EQTotal_Fee", "FITotal_Fee", "PETotal_Fee", "AltMiscTotal_Fee", "CashTotal_Fee")]
                fee_vals = [x for x in fee_parts if x is not None and x > 0]
                if fee_vals and mkt_k and mkt_k > 0:
                    tot_f = sum(fee_vals) * 1000.0
                    snap["fee_usd"] = round(tot_f, 2)
                    snap["fee_bps"] = round(tot_f / (mkt_k * 1000.0) * 10000.0, 1)

            aux = aux_by_plan.setdefault(plan_key, {})
            for k in (
                "InvestmentConsultantName", "ActFundedRatio_GASB", "InvestmentReturnAssumption_GASB",
                "InvestmentReturn_1yr", "InvestmentReturn_5yr", "InvestmentReturn_10yr",
                "EQTotal_Actl", "FITotal_Actl", "PETotal_Actl", "Hedge_Actl", "PrivateDebt_Actl",
                "COMDTotal_Actl", "RECore_Actl", "REIT_Actl", "REMisc_Actl", "CashTotal_Actl",
                "AltMiscTotal_Actl", "EQTotal_Fee", "FITotal_Fee", "PETotal_Fee", "AltMiscTotal_Fee", "CashTotal_Fee",
            ):
                if r.get(k) not in (None, "", "None"):
                    prev_fy = aux.get(f"_{k}_fy", -1)
                    if fy >= prev_fy:
                        aux[k] = r.get(k)
                        aux[f"_{k}_fy"] = fy

            if mkt_k is None:
                continue
            cur = latest_by_plan.get(plan_key)
            if cur is None or fy > (safe_int(cur.get("fy")) or 0):
                latest_by_plan[plan_key] = r

        records: List[Dict[str, Any]] = []
        by_sub: Dict[str, int] = {}

        for plan_key, r in latest_by_plan.items():
            mkt_k = safe_float(r.get("MktAssets_net"))
            if mkt_k is None:
                continue
            aum_usd = mkt_k * 1000.0
            if aum_usd < min_aum or aum_usd > max_aum:
                continue

            full_name = clean_org_name(r.get("PlanFullName") or plan_key)
            state = (r.get("StateAbbrev") or "").strip().upper() or None
            sub = self._classify_public_db(full_name, r.get("AdministeringGovt"))
            ppd_slug = stable_id("ppd", plan_key, state or "")[:12]

            merged_meta = dict(r)
            merged_meta.update({k: v for k, v in aux_by_plan.get(plan_key, {}).items() if not k.startswith("_")})
            merged_meta["ppd_history"] = [
                v for _, v in sorted((history_by_plan.get(plan_key) or {}).items())
                if len(v) > 2
            ]

            rec = InstitutionRecord(
                id=f"ppd:{ppd_slug}",
                name=full_name,
                segment="public_db",
                sub_segment=sub,
                ppd_id=plan_key,
                state=state,
                aum_usd=aum_usd,
                aum_as_of_year=safe_int(r.get("fy")),
                source_name="Public Plans Data (Boston College CRR)",
                source_url="https://publicplansdata.org/public-plans-database/",
                raw_meta=merged_meta,
            )
            records.append(rec.to_row())
            by_sub[sub] = by_sub.get(sub, 0) + 1

        records.sort(key=lambda x: -(x.get("aum_usd") or 0.0))
        upserted = self.store.upsert_institutions(records)
        return {
            "processed": len(rows),
            "unique_plans_seen": len(latest_by_plan),
            "upserted": upserted,
            "by_sub_segment": by_sub,
        }
