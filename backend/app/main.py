"""FastAPI application – run with:  uvicorn app.main:app --reload --port 8000"""
import logging
import uuid

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlalchemy import text

from . import config, conversation, service
from .db import ACTIVE_DB, engine, session_scope
from .classifier.router import classify as route_question
from .llm.provider import llm_status
from .models import Base, QueryLog
from .queries.base import Ctx, as_of_date, clear_caches
from .queries.handlers import home_kpis
from .queries.registry import can_access, questions
from .security import DEMO_USERS, get_user

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

app = FastAPI(title="Flight Deck – Intelligent Query Layer", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=config.CORS_ORIGINS, allow_methods=["*"], allow_headers=["*"])


@app.on_event("startup")
def startup():
    Base.metadata.create_all(engine)  # creates query_log etc. if missing (data via app.seed)
    clear_caches()
    from .classifier.embeddings import get_embedder
    from .classifier.ml import get_classifier
    get_embedder()     # build + store catalog embeddings once at start-up
    get_classifier()   # load the encoder and train the intent classifier once


class AskIn(BaseModel):
    text: str = Field(default="", max_length=500)
    session_id: str | None = None
    user_id: str = "ceo"
    action: dict | None = None


class FeedbackIn(BaseModel):
    log_id: int
    value: int = Field(ge=-1, le=1)


@app.post("/api/ask")
def ask(body: AskIn):
    if not body.text.strip() and not body.action:
        raise HTTPException(400, "Please type a question.")
    sid = body.session_id or str(uuid.uuid4())
    resp = service.ask(body.text.strip(), sid, get_user(body.user_id), body.action)
    resp["session_id"] = sid
    return resp


class ClassifyIn(BaseModel):
    text: str = Field(max_length=500)
    use_llm: bool | None = None
    context_question_id: str | None = None
    context_params: dict | None = None


@app.post("/api/classify")
def classify_only(body: ClassifyIn):
    """Reusable classification service: routes a question WITHOUT running any query.
    Other 1Inspira applications can call this with their own catalog configuration."""
    last = {"question_id": body.context_question_id, "params": body.context_params or {}} \
        if body.context_question_id in questions() else None
    d = route_question(body.text, last, as_of_date(),
                       use_llm=config.LLM_ROUTING if body.use_llm is None else body.use_llm)
    q = questions().get(d.question_id or "", {})
    return {"route": d.route, "layer": d.layer, "question_id": d.question_id, "domain": q.get("domain"),
            "intent": q.get("intent"), "canonical_question": q.get("canonical"), "params": d.params,
            "confidence": round(d.confidence, 3), "reason": d.reason, "message": d.message,
            "options": d.options, "confirm": d.confirm, "llm_model": d.llm.model if d.llm else None,
            "classify_ms": d.classify_ms, "llm_ms": round(d.llm.latency_ms, 1) if d.llm else 0}


@app.post("/api/session/reset")
def reset(body: dict):
    conversation.reset(body.get("session_id", ""))
    return {"ok": True}


@app.post("/api/feedback")
def feedback(body: FeedbackIn):
    with session_scope() as s:
        row = s.get(QueryLog, body.log_id)
        if not row:
            raise HTTPException(404, "unknown answer")
        row.feedback = body.value
    return {"ok": True}


@app.get("/api/users")
def users():
    return [{"id": u.user_id, "name": u.name, "title": u.title, "description": u.description,
             "domains": list(u.domains)} for u in DEMO_USERS.values()]


@app.get("/api/catalog")
def catalog(user_id: str = "ceo"):
    u = get_user(user_id)
    groups: dict[str, list] = {}
    for qid, q in questions().items():
        groups.setdefault(q["domain"], []).append({
            "question_id": qid, "label": q.get("plain_label") or q["canonical"], "canonical": q["canonical"],
            "intent": q["intent"], "title": q["title"], "allowed": can_access(u, qid),
            "metric": q["metric"], "examples": q.get("paraphrases", [])[:3]})
    return {"as_of": str(as_of_date()), "domains": [{"domain": d, "questions": v} for d, v in groups.items()]}


@app.get("/api/kpis")
def kpis(user_id: str = "ceo"):
    u = get_user(user_id)
    return {"as_of": str(as_of_date()), "tiles": home_kpis(Ctx(u, as_of_date(), {})),
            "scope_note": u.scope_note({"DA": "Data & AI", "DE": "Digital Engineering", "CI": "Cloud & Infrastructure",
                                        "EA": "Enterprise Applications", "CS": "Cybersecurity"})}


@app.get("/api/health")
def health():
    try:
        with engine.connect() as c:
            c.execute(text("select 1"))
        db = {"ok": True, "active": ACTIVE_DB}
    except Exception as exc:
        db = {"ok": False, "active": ACTIVE_DB, "error": str(exc)[:120]}
    return {"db": db, "llm": llm_status(), "llm_enabled": config.LLM_ENABLED, "as_of": str(as_of_date())}


@app.get("/api/metrics")
def metrics(limit: int = 50):
    with engine.connect() as conn:
        return _metrics(conn, limit)


def _metrics(conn, limit: int):
    def q(sql, **p):
        return [dict(r) for r in conn.execute(text(sql), p).mappings().all()]
    tot = q("""SELECT COUNT(*) questions,
        COUNT(*) FILTER (WHERE llm_calls = 0) no_ai,
        COALESCE(SUM(llm_calls),0) llm_calls, COALESCE(SUM(prompt_tokens),0) prompt_tokens,
        COALESCE(SUM(completion_tokens),0) completion_tokens, COALESCE(SUM(est_cost_usd),0) cost_usd,
        COALESCE(SUM(llm_failovers),0) llm_failures,
        COALESCE(percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms),0) p50_ms,
        COALESCE(percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms),0) p95_ms,
        COUNT(*) FILTER (WHERE route='clarify') clarify, COUNT(*) FILTER (WHERE route='unsupported') unsupported,
        COUNT(*) FILTER (WHERE route IN ('error')) errors,
        COUNT(*) FILTER (WHERE feedback = 1) thumbs_up, COUNT(*) FILTER (WHERE feedback = -1) thumbs_down
        FROM query_log""")[0]
    n = tot["questions"] or 1
    tot["no_ai_pct"] = round(tot["no_ai"] / n * 100, 1)
    tot["cost_per_question_usd"] = tot["cost_usd"] / n
    tot["cost_per_1000_usd"] = tot["cost_usd"] / n * 1000
    by_layer = q("""SELECT layer, COUNT(*) n, ROUND(CAST(percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms) AS numeric),1) p50_ms,
        ROUND(CAST(percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) AS numeric),1) p95_ms, SUM(llm_calls) llm_calls
        FROM query_log GROUP BY 1 ORDER BY 2 DESC""")
    by_route = q("SELECT route, COUNT(*) n FROM query_log GROUP BY 1 ORDER BY 2 DESC")
    by_question = q("""SELECT question_id, COUNT(*) n, ROUND(AVG(confidence)::numeric,2) avg_conf FROM query_log
        WHERE question_id IS NOT NULL GROUP BY 1 ORDER BY 2 DESC""")
    models = q("""SELECT unnest(string_to_array(NULLIF(models_used,''), ',')) model, COUNT(*) n FROM query_log GROUP BY 1 ORDER BY 2 DESC""")
    recent = q("""SELECT id, ts, user_id, question, route, layer, question_id, confidence, llm_calls, models_used,
        llm_failovers llm_failures, prompt_tokens + completion_tokens tokens, est_cost_usd, ROUND(latency_ms::numeric,0) latency_ms, feedback
        FROM query_log ORDER BY id DESC LIMIT :lim""", lim=limit)
    for r in recent:
        r["ts"] = r["ts"].isoformat(timespec="seconds")
    try:
        from .classifier.ml import get_classifier
        clf = get_classifier()
        classifier = clf.status() if clf else {"encoder": "off"}
    except Exception as exc:
        classifier = {"encoder": "unavailable", "fallback_reasons": [str(exc)[:160]]}
    return {"totals": tot, "by_layer": by_layer, "by_route": by_route, "by_question": by_question,
            "models": models, "recent": recent, "llm": llm_status(), "classifier": classifier}
