"""Shared building blocks for approved queries.

Only whitelisted dimensions and fixed SQL fragments are ever concatenated; every
user-supplied value is passed as a bind parameter. No AI-generated SQL is executed.
"""
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache

from .. import fiscal
from ..db import fetch_all
from ..security import UserScope

JOINS = ("JOIN business_units b ON b.id = {a}.bu_id "
         "JOIN practices p ON p.id = {a}.practice_id "
         "JOIN geographies g ON g.id = {a}.geography_id ")

FACTS = {
    "opp": "FROM opportunities o " + JOINS.format(a="o") +
           "JOIN customers c ON c.id = o.customer_id JOIN sales_owners s ON s.id = o.owner_id ",
    "snap": "FROM pipeline_snapshots ps " + JOINS.format(a="ps"),
    "rev": "FROM revenue_entries r " + JOINS.format(a="r") + "JOIN customers c ON c.id = r.customer_id ",
    "inv": "FROM invoices i " + JOINS.format(a="i") + "JOIN customers c ON c.id = i.customer_id "
           "LEFT JOIN LATERAL (SELECT COALESCE(SUM(pm.amount_inr), 0) AS paid FROM payments pm "
           "WHERE pm.invoice_id = i.id AND pm.paid_date <= :as_of) pay ON TRUE ",
    "unb": "FROM unbilled_work u " + JOINS.format(a="u") + "JOIN customers c ON c.id = u.customer_id ",
}

DIMS = {
    "bu": ("b.name", "Business Unit"),
    "customer": ("c.name", "Customer"),
    "practice": ("p.name", "Practice"),
    "geography": ("g.name", "Geography"),
    "owner": ("s.name", "Sales Owner"),
    "blocker": ("u.blocker", "Reason not yet billed"),
}
STAGE_COL = {"opp": "o.stage", "snap": "ps.stage"}
FACT_DIMS = {
    "opp": {"bu", "customer", "practice", "geography", "stage", "owner"},
    "snap": {"bu", "practice", "geography", "stage"},
    "rev": {"bu", "customer", "practice", "geography"},
    "inv": {"bu", "customer", "practice", "geography"},
    "unb": {"bu", "customer", "practice", "geography", "blocker"},
}
DIM_LABELS = {**{k: v[1] for k, v in DIMS.items()}, "stage": "Sales Stage", "status": "Billing Status",
              "month": "Month"}


def dim_sql(fact: str, dim: str) -> str:
    if dim not in FACT_DIMS[fact]:
        raise ValueError(f"Dimension '{dim}' is not available for this question")
    if dim == "stage":
        return STAGE_COL[fact]
    return DIMS[dim][0]


@dataclass
class Ctx:
    """Everything a handler needs: who is asking, as-of date and resolved params."""
    user: UserScope
    as_of: date
    params: dict = field(default_factory=dict)

    def p(self, key, default=None):
        v = self.params.get(key)
        return default if v in (None, [], "") else v


def where(fact: str, ctx: Ctx, binds: dict, skip: tuple = ()) -> str:
    """Filters from the question + the user's access scope (always applied)."""
    parts = ["1=1"]
    for key, col in (("bu", "b.name"), ("geography", "g.name"), ("practice", "p.name"),
                     ("customer", "c.name"), ("stage", STAGE_COL.get(fact))):
        if key in skip or col is None or key not in FACT_DIMS[fact]:
            continue
        vals = ctx.p(key)
        if vals:
            binds[f"f_{key}"] = list(vals)
            parts.append(f"{col} = ANY(:f_{key})")
    # --- row-level security (server side, not optional) ---
    if ctx.user.bu_codes:
        binds["scope_bu"] = list(ctx.user.bu_codes)
        parts.append("b.code = ANY(:scope_bu)")
    if ctx.user.geographies:
        binds["scope_geo"] = list(ctx.user.geographies)
        parts.append("g.name = ANY(:scope_geo)")
    return " AND ".join(parts)


def run(sql: str, binds: dict) -> list[dict]:
    rows = fetch_all(sql, binds)
    out = []
    for r in rows:
        out.append({k: (float(v) if hasattr(v, "as_integer_ratio") and not isinstance(v, (int, bool))
                        else v) for k, v in r.items()})
    return out


# ------------------------------------------------------------------ periods
def resolve_period(ctx: Ctx, default: str = "current_quarter") -> dict:
    """Turn the period parameter into concrete dates and a readable label."""
    spec = ctx.p("period") or {"type": default}
    if isinstance(spec, str):
        spec = {"type": spec}
    as_of = ctx.as_of
    cur = fiscal.quarter_of(as_of)
    t = spec.get("type")
    if t == "previous_quarter":
        fq = cur.prev()
    elif t == "quarter":
        fq = fiscal.FiscalQuarter(int(spec["fy"]), int(spec["q"]))
    elif t in ("fy", "ytd", "previous_fy"):
        fy = cur.fy - 1 if t == "previous_fy" else int(spec.get("fy", cur.fy))
        start = fiscal.fy_start(fy)
        end = min(fiscal.fy_start(fy + 1) - fiscal.timedelta(days=1), as_of)
        running = end >= as_of
        return {"type": "fy", "start": start, "end": end, "label": f"FY{str(fy)[-2:]}" +
                (" so far" if running else ""), "running": running, "fy": fy}
    elif t == "last_n_months":
        n = int(spec.get("n", 6))
        start = fiscal.add_months(fiscal.month_start(as_of), -(n - 1))
        return {"type": "months", "start": start, "end": as_of, "label": f"last {n} months",
                "running": True, "n": n}
    else:
        fq = cur
    if fq.start > as_of:
        fq = cur
    running = fq == cur
    end = as_of if running else fq.end
    label = f"{fq.label} ({fq.months_label})" + (" so far" if running else "")
    return {"type": "quarter", "start": fq.start, "end": end, "label": label, "running": running,
            "fq": fq, "full_end": fq.end}


@lru_cache(maxsize=1)
def bu_names() -> dict[str, str]:
    return {r["code"]: r["name"] for r in fetch_all("select code, name from business_units", {})}


@lru_cache(maxsize=1)
def source_meta() -> dict[str, dict]:
    rows = fetch_all("select source, description, as_of_date, refreshed_at from data_source_meta", {})
    return {r["source"]: r for r in rows}


def as_of_date() -> date:
    meta = source_meta()
    return meta["crm"]["as_of_date"] if "crm" in meta else date.today()


def clear_caches() -> None:
    bu_names.cache_clear()
    source_meta.cache_clear()
