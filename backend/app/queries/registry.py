"""Query registry: maps catalog question IDs to approved handlers, enforces access,
and wraps results with metric definitions, source and freshness metadata."""
import time
from functools import lru_cache
from pathlib import Path

import yaml

from .. import config
from ..security import UserScope
from .base import DIM_LABELS, Ctx, as_of_date, bu_names, source_meta
from .handlers import HANDLERS

CATALOG_PATH = Path(__file__).resolve().parent.parent / "catalog" / "catalog.yaml"


class AccessDenied(Exception):
    pass


@lru_cache(maxsize=1)
def load_catalog() -> dict:
    data = yaml.safe_load(CATALOG_PATH.read_text())
    qs = {q["id"]: q for q in data["questions"]}
    for q in qs.values():
        if q["handler"] not in HANDLERS:
            raise ValueError(f"{q['id']}: unknown handler {q['handler']}")
    return {"concepts": data["concepts"], "questions": qs}


def questions() -> dict:
    return load_catalog()["questions"]


def can_access(user: UserScope, qid: str) -> bool:
    return questions()[qid]["domain"] in user.domains


def _clean_params(q: dict, params: dict) -> tuple[dict, list[str]]:
    """Keep only parameters this question supports; report what was dropped."""
    p = dict(params or {})
    notes = []
    gb = p.get("group_by")
    if gb:
        allowed = set(q.get("drilldown_dims", [])) | ({q["default_group_by"]} if q.get("default_group_by") else set())
        if gb == "status" and q["id"] == "BIL-003":
            p.pop("group_by")
        elif gb not in allowed:
            notes.append(f"A breakdown by {DIM_LABELS.get(gb, gb).lower()} isn't available for this question; "
                         f"showing the standard view.")
            p.pop("group_by")
    if not p.get("group_by") and "group_by" not in (params or {}):
        # "Compare India and US" -> break down by the dimension the user named twice
        multi = next((d for d in ("geography", "bu", "practice", "customer")
                      if len(p.get(d) or []) >= 2 and d in q.get("drilldown_dims", [])), None)
        if multi:
            p["group_by"] = multi
        elif q.get("default_group_by"):
            p["group_by"] = q["default_group_by"]
    return p, notes


def _filters_text(p: dict) -> list[str]:
    out = []
    for k, lbl in (("bu", "Business Unit"), ("geography", "Geography"), ("practice", "Practice"),
                   ("customer", "Customer"), ("stage", "Stage")):
        if p.get(k):
            out.append(f"{lbl}: {', '.join(p[k])}")
    if p.get("top_n"):
        out.append(f"Top {p['top_n']}")
    if p.get("days"):
        out.append(f"More than {p['days']} days")
    return out


def execute(qid: str, params: dict, user: UserScope) -> dict:
    q = questions()[qid]
    if not can_access(user, qid):
        raise AccessDenied(f"Your role ({user.title}) does not include {q['domain']} data.")
    p, notes = _clean_params(q, params)
    ctx = Ctx(user=user, as_of=as_of_date(), params=p)
    t0 = time.perf_counter()
    res = HANDLERS[q["handler"]](ctx)
    ms = (time.perf_counter() - t0) * 1000
    meta = source_meta().get(q["source"], {})
    dash = f"{config.DASHBOARD_BASE_URL}/{q['dashboard']}"
    return {
        "kind": "answer",
        "question_id": qid,
        "domain": q["domain"],
        "intent": q["intent"],
        "title": q["title"],
        **res,
        "insights": res.get("insights", []),
        "notes": notes + res.get("notes", []),
        "metric_definition": q["metric"],
        "source": {"name": meta.get("description", q["source"]),
                   "as_of": str(meta.get("as_of_date", ctx.as_of)),
                   "query_id": q["handler"], "approved": True},
        "filters_applied": _filters_text(p),
        "scope_note": user.scope_note(bu_names()),
        "params": p,
        "follow_ups": [f for f in q.get("follow_ups", []) if not f.get("question") or can_access(user, f["question"])],
        "dashboard_url": dash if config.DASHBOARD_BASE_URL else None,
        "query_ms": round(ms, 1),
    }
