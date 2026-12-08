"""Orchestrates one question end-to-end: classify -> execute approved query -> (optional) AI
interpretation -> response, with telemetry for every step."""
import logging
import time

from . import config, conversation
from .classifier.router import Decision, classify
from .db import session_scope
from .interpret import interpret
from .models import QueryLog
from .queries.base import DIM_LABELS, as_of_date
from .queries.registry import AccessDenied, can_access, execute, questions
from .security import UserScope

log = logging.getLogger("flightdeck.service")


def _suggestions(user: UserScope, prefer_domain: str | None = None) -> list[dict]:
    order = ["REV-001", "SAL-001", "BIL-001", "REV-002", "BIL-002", "SAL-003"]
    if prefer_domain:
        order = [q for q in questions() if questions()[q]["domain"] == prefer_domain][:3] + order
    out = []
    for qid in dict.fromkeys(order):
        if can_access(user, qid):
            q = questions()[qid]
            out.append({"label": q.get("plain_label") or q["canonical"], "question_id": qid, "params": {}})
    return out[:4]


def _extra_evidence(qid: str, params: dict, user: UserScope) -> dict:
    """For 'why' follow-ups: run the same approved query along other permitted dimensions."""
    q = questions()[qid]
    cur = params.get("group_by")
    extra = {}
    for dim in [d for d in q.get("drilldown_dims", []) if d != cur][:2]:
        try:
            r = execute(qid, {**params, "group_by": dim}, user)
        except Exception:
            continue
        rows = r.get("table", {}).get("rows", [])[:4]
        keys = [c["key"] for c in r["table"]["columns"]][:5]
        extra[f"by_{dim}"] = {"label": DIM_LABELS.get(dim, dim),
                              "rows": [{k: row.get(k) for k in keys} for row in rows],
                              "columns": r["table"]["columns"][:5]}
    return extra


def _llm_stats(*results) -> dict:
    calls, pt, ct, cost, ms, models = 0, 0, 0, 0.0, 0.0, []
    for r in results:
        if r is None:
            continue
        calls += 1
        pt += r.prompt_tokens
        ct += r.completion_tokens
        cost += r.cost_usd
        ms += r.latency_ms
        models.append(r.model)
    return {"calls": calls, "prompt_tokens": pt, "completion_tokens": ct, "cost_usd": round(cost, 7),
            "llm_ms": round(ms, 1), "models": models}


def ask(text: str, session_id: str, user: UserScope, action: dict | None = None, log_it: bool = True) -> dict:
    t0 = time.perf_counter()
    sess = conversation.get(session_id)
    last = sess["last"] if sess["last"] and sess["last"].get("user_id") == user.user_id else None
    as_of = as_of_date()
    action = action or {}
    llm_results, failed_attempts = [], []

    # ---------------- decide what to do
    if action.get("question_id") and not action.get("follow_up"):
        d = Decision("answer", "L0_direct", action["question_id"], dict(action.get("params") or {}), 1.0,
                     reason="selected from menu")
    elif action.get("follow_up") and last:
        fu = action
        if fu.get("explain"):
            d = Decision("explain", "L0_direct", last["question_id"], last["params"], 1.0, reason="explain button")
        else:
            qid = fu.get("question_id") or last["question_id"]
            base = dict(last["params"]) if qid == last["question_id"] else \
                {k: v for k, v in last["params"].items() if k in ("bu", "geography", "practice", "customer")}
            for k in ("group_by", "top_n", "days", "period"):
                if fu.get("params", {}).get(k) is not None:
                    base[k] = fu["params"][k]
                elif fu.get(k) is not None:
                    base[k] = fu[k]
            if qid == "BIL-001" and base.get("period"):
                base.pop("period")
            d = Decision("answer", "L0_direct", qid, base, 1.0, reason="follow-up button")
    else:
        d = classify(text, last, as_of, use_llm=config.LLM_ROUTING)
        if d.llm:
            llm_results.append(d.llm)
        failed_attempts += [a for a in d.llm_attempts if not a.get("ok")]

    # ---------------- act
    query_ms = 0.0
    resp: dict
    try:
        if d.route == "answer":
            resp = execute(d.question_id, d.params, user)
            query_ms = resp["query_ms"]
            if questions()[d.question_id].get("needs_ai"):
                expl, lr = interpret(text or questions()[d.question_id]["canonical"], resp)
                resp["explanation"] = expl
                failed_attempts += [a for a in expl.get("attempts", []) if not a.get("ok")]
                if lr:
                    llm_results.append(lr)
        elif d.route == "explain":
            base = execute(d.question_id, d.params, user)
            extra = _extra_evidence(d.question_id, d.params, user)
            query_ms = base["query_ms"]
            expl, lr = interpret(text or "Why is this the case?", base, extra)
            failed_attempts += [a for a in expl.get("attempts", []) if not a.get("ok")]
            if lr:
                llm_results.append(lr)
            resp = {**base, "kind": "explanation", "explanation": expl,
                    "evidence_tables": [{"title": f"By {v['label'].lower()}", "columns": v["columns"], "rows": v["rows"]}
                                        for v in extra.values()],
                    "headline": f"Why: {base['title'].lower()} – {base['headline']}"}
        elif d.route == "clarify":
            opts = [o for o in d.options if can_access(user, o["question_id"])]
            resp = {"kind": "clarify", "message": d.message, "options": opts, "confirm": d.confirm}
        else:
            resp = {"kind": "unsupported", "message": d.message, "suggestions": []}
    except AccessDenied as exc:
        resp = {"kind": "denied", "message": f"{exc} Ask your Flight Deck administrator if you need access.",
                "suggestions": []}
    except Exception as exc:  # never show a stack trace to an executive
        log.exception("query failed")
        resp = {"kind": "error", "message": "Something went wrong while fetching the data. The team has been notified – "
                                            "please try again or pick a suggested question.",
                "suggestions": [], "error": str(exc)[:200]}

    total_ms = (time.perf_counter() - t0) * 1000
    st = _llm_stats(*llm_results)
    resp.update({
        "user_id": user.user_id,
        "route": d.route, "layer": d.layer, "confidence": round(d.confidence, 2), "routing_reason": d.reason,
        "answered_without_ai": st["calls"] == 0,
        "timing": {"total_ms": round(total_ms, 1), "classify_ms": round(max(d.classify_ms, 0), 1),
                   "query_ms": query_ms, "llm_ms": st["llm_ms"]},
        # failures = Llama calls that errored/timed out, where the answer fell back to rules
        "llm": {**st, "failed_attempts": failed_attempts, "failures": len(failed_attempts)},
    })
    if resp["kind"] in ("answer", "explanation"):
        resp.setdefault("question_id", d.question_id)
    conversation.remember(session_id, text or d.reason, resp)
    if log_it:
        resp["log_id"] = _log(text or f"[{d.reason}] {d.question_id}", session_id, user, d, resp)
    return resp


def _log(question, session_id, user, d: Decision, resp) -> int | None:
    try:
        q = questions().get(resp.get("question_id") or "", {})
        with session_scope() as s:
            row = QueryLog(session_id=session_id[:64], user_id=user.user_id, question=question[:2000],
                           route=resp["kind"], layer=d.layer, question_id=resp.get("question_id"),
                           domain=q.get("domain"), intent=q.get("intent"), confidence=d.confidence,
                           llm_calls=resp["llm"]["calls"], models_used=",".join(resp["llm"]["models"]),
                           llm_failovers=resp["llm"]["failures"], prompt_tokens=resp["llm"]["prompt_tokens"],
                           completion_tokens=resp["llm"]["completion_tokens"], est_cost_usd=resp["llm"]["cost_usd"],
                           latency_ms=resp["timing"]["total_ms"], classify_ms=resp["timing"]["classify_ms"],
                           query_ms=resp["timing"]["query_ms"], llm_ms=resp["timing"]["llm_ms"],
                           success=resp["kind"] != "error", error=resp.get("error"),
                           details={"params": resp.get("params"), "reason": d.reason,
                                    "failed_attempts": resp["llm"]["failed_attempts"]})
            s.add(row)
            s.flush()
            return row.id
    except Exception:
        log.exception("telemetry write failed")
        return None
