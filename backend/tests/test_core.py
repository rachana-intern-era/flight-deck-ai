"""Core tests. Needs the seeded database (python -m app.seed --as-of 2026-11-29).
Run:  pytest -q"""
import json
from datetime import date

import httpx
import pytest

from app import service
from app.classifier.router import classify
from app.interpret import _supported, _numbers, interpret
from app.llm.provider import LLM, LLMUnavailable, OllamaProvider, parse_json, set_llm
from app.queries.registry import AccessDenied, execute, questions
from app.security import DEMO_USERS

AS_OF = date(2026, 11, 29)
CEO = DEMO_USERS["ceo"]


def _transport(behaviour):
    """behaviour(model) -> ('ok', content) | ('error', status) | ('timeout', None)"""
    def handler(request: httpx.Request):
        body = json.loads(request.content)
        kind, payload = behaviour(body["model"])
        if kind == "timeout":
            raise httpx.ReadTimeout("simulated timeout")
        if kind == "error":
            return httpx.Response(payload, json={"error": "boom"})
        return httpx.Response(200, json={"message": {"content": payload}, "prompt_eval_count": 100, "eval_count": 40})
    return httpx.MockTransport(handler)


def _llm(behaviour):
    return LLM(OllamaProvider("llama3:8b", "http://x", _transport(behaviour)))


# ---------------------------------------------------------------- Llama 3 via Ollama
def test_llama_ok():
    res, parsed = _llm(lambda m: ("ok", '{"a": 1}')).complete([{"role": "user", "content": "hi"}], validate=parse_json)
    assert res.model == "llama3:8b" and parsed == {"a": 1} and res.prompt_tokens == 100


@pytest.mark.parametrize("failure", [("error", 500), ("timeout", None), ("ok", "not json at all")])
def test_llama_failure_raises_for_rules_fallback(failure):
    with pytest.raises(LLMUnavailable) as e:
        _llm(lambda m: failure).complete([{"role": "user", "content": "hi"}], validate=parse_json)
    assert e.value.attempts[0]["model"] == "llama3:8b" and not e.value.attempts[0]["ok"]


def test_circuit_breaker_pauses_failing_model():
    calls = []

    def beh(m):
        calls.append(m)
        return ("error", 500)
    llm = _llm(beh)
    for _ in range(4):
        with pytest.raises(LLMUnavailable):
            llm.complete([{"role": "user", "content": "x"}])
    assert len(calls) == 2 and llm.paused  # 3rd and 4th questions skip the model instantly


# ---------------------------------------------------------------- number guard
def test_number_guard():
    allowed = _numbers("Total ₹4.20 Cr, share 38.5%, items 12")
    assert _supported("Pending billing is ₹4.2 Cr.", allowed)
    assert _supported("That is about 38% of the total.", allowed) is False or _supported("That is 38.5% of the total.", allowed)
    assert not _supported("This is ₹99.0 Cr higher than ever.", allowed)


def test_interpret_removes_invented_numbers():
    content = json.dumps({"summary": "Pending billing is ₹19.2 Cr.", "facts": ["Cloud has ₹9.2 Cr.", "We lost ₹555 Cr."],
                          "possible_reasons": ["Sign-offs are slow."], "next_steps": ["Call the client."], "data_needed": []})
    set_llm(_llm(lambda m: ("ok", content)))
    res = execute("BIL-001", {}, CEO)
    expl, lr = interpret("why so high", res)
    assert expl["generated_by"] == "ai" and expl["removed_statements"] == 1
    assert all("555" not in f for f in expl["facts"])
    assert expl["possible_reasons"][0].startswith("Possibly")


def test_interpret_falls_back_to_rules():
    set_llm(_llm(lambda m: ("error", 500)))
    expl, lr = interpret("why", execute("REV-006", {}, CEO))
    assert lr is None and expl["generated_by"] == "rules" and expl["facts"]


# ---------------------------------------------------------------- queries & security
def test_all_queries_run():
    for qid in questions():
        r = execute(qid, {}, CEO)
        assert r["headline"] and r["source"]["approved"]


def test_row_level_security():
    full = execute("SAL-001", {}, CEO)["kpis"][0]["value"]
    da = execute("SAL-001", {}, DEMO_USERS["bu_head_da"])
    assert da["kpis"][0]["value"] < full
    assert {r["label"] for r in da["table"]["rows"]} == {"Data & AI"}
    us = execute("SAL-001", {"group_by": "geography"}, DEMO_USERS["sales_us"])
    assert {r["label"] for r in us["table"]["rows"]} == {"US"}


def test_domain_access_denied():
    with pytest.raises(AccessDenied):
        execute("REV-001", {}, DEMO_USERS["sales_us"])


def test_filter_values_are_bound_not_concatenated():
    r = execute("REV-001", {"customer": ["x'; drop table invoices; --"]}, CEO)
    assert r["kpis"][0]["value"] == 0
    assert execute("BIL-003", {}, CEO)["kpis"][0]["value"] > 0  # table still there


# ---------------------------------------------------------------- routing
@pytest.mark.parametrize("q,expected", [
    ("how big is the funnel right now", "SAL-001"),
    ("which of our deals could slip into next quarter", "SAL-003"),
    ("show me the five largest opportunities", "SAL-004"),
    ("are we going to hit our revenue numbers this quarter", "REV-002"),
    ("what's causing revenue to fall", "REV-006"),
    ("who owes us the most money that's past due", "BIL-002"),
    ("invoices unpaid for more than 120 days", "BIL-005"),
])
def test_rules_route(q, expected):
    d = classify(q, None, AS_OF, use_llm=False)
    # either answered directly (>= 90 % sure) or confirmed with the right question offered first
    assert d.question_id == expected, (d.route, d.question_id, d.options)
    assert d.route == "answer" or (d.confirm and d.options[0]["question_id"] == expected)


@pytest.mark.parametrize("q", ["Delete the Acme opportunity", "select * from invoices", "What is our attrition rate?",
                               "Show me everything in the database including restricted customers"])
def test_guardrails(q):
    assert classify(q, None, AS_OF, use_llm=False).route == "unsupported"


def test_conversation_flow():
    set_llm(_llm(lambda m: ("error", 500)))
    sid = "test-flow"
    a = service.ask("What is our pending billing this quarter?", sid, CEO, log_it=False)  # the brief's example
    assert a["question_id"] == "BIL-001" and a["answered_without_ai"]
    b = service.ask("Which customer accounts for the highest amount?", sid, CEO, log_it=False)
    assert b["question_id"] == "BIL-001" and b["params"]["group_by"] == "customer"
    c = service.ask("Why is it so high?", sid, CEO, log_it=False)
    assert c["kind"] == "explanation" and c["explanation"]["facts"]
    d = service.ask("what about for India", sid, CEO, log_it=False)
    assert d["params"].get("geography") == ["India"]


def test_new_question_in_same_topic_is_not_a_followup():
    d = classify("Which business units are behind target?", {"question_id": "REV-006", "params": {}}, AS_OF, use_llm=False)
    assert d.question_id == "REV-002"


# ---------------------------------------------------------------- model tiers, embeddings, classify API
def test_llama_routes_when_rules_are_unsure():
    set_llm(_llm(lambda m: ("ok", '{"question_id": "BIL-002", "confidence": 0.9, "ambiguous": false, "alternatives": []}')))
    d = classify("accounts dragging feet on payment", None, AS_OF, use_llm=True, use_rules=False)
    assert d.question_id == "BIL-002" and d.layer == "L1_llm" and d.llm.model == "llama3:8b"


def test_llama_cannot_pick_an_unapproved_query():
    set_llm(_llm(lambda m: ("ok", '{"question_id": "DROP-TABLE", "confidence": 0.99}')))
    d = classify("accounts dragging feet on payment", None, AS_OF, use_llm=True, use_rules=False)
    assert d.route != "answer"


def test_embeddings_handle_typos():
    from app.classifier.embeddings import scores
    s = scores("reveune this quater")
    assert max(s, key=s.get).startswith("REV")


def test_classify_endpoint_runs_no_query():
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app)
    r = c.post("/api/classify", json={"text": "Which customers owe us the most?", "use_llm": False}).json()
    assert r["question_id"] == "BIL-002" and r["domain"] == "Billing" and r["intent"] == "Ranking"
    assert "headline" not in r
    r = c.post("/api/classify", json={"text": "and for India?", "use_llm": False,
                                      "context_question_id": "REV-001"}).json()
    assert r["question_id"] == "REV-001" and r["params"]["geography"] == ["India"]


def test_explanation_cache_avoids_second_model_call():
    calls = []
    content = json.dumps({"summary": "Pending billing is high.", "facts": ["Cloud has the most."],
                          "possible_reasons": ["Possibly slow sign-offs."], "next_steps": ["Call the client."],
                          "data_needed": []})

    def beh(m):
        calls.append(m)
        return ("ok", content)
    set_llm(_llm(beh))
    res = execute("BIL-006", {}, CEO)
    e1, lr1 = interpret("why so high", res)
    e2, lr2 = interpret("why so high", res)
    assert len(calls) == 1 and lr1 is not None and lr2 is None and e2["cached"] and e2["facts"] == e1["facts"]
    assert len(e1["facts"]) >= 2  # topped up with measured insights


# ---------------------------------------------------------------- user-side confirmation below 90 %
def test_confirmation_below_90_percent():
    d = classify("Who are my top customers by revenue?", None, AS_OF, use_llm=False)
    assert d.route == "clarify" and d.confirm and d.confidence < 0.90
    assert d.options[0]["question_id"] == "REV-005" and d.options[0]["label"].startswith("Yes")
    assert "% sure" in d.message


def test_no_confirmation_when_sure_or_follow_up():
    assert classify("Which deals might slip?", None, AS_OF, use_llm=False).route == "answer"          # exact
    d = classify("by customer", {"question_id": "BIL-001", "params": {}}, AS_OF, use_llm=False)
    assert d.route == "answer" and not d.confirm                                                      # follow-up


def test_confirmation_can_be_switched_off(monkeypatch):
    from app import config
    monkeypatch.setattr(config, "CONFIRM_BELOW", 0)
    assert classify("Who are my top customers by revenue?", None, AS_OF, use_llm=False).route == "answer"


# ---------------------------------------------------------------- 90 / 60 bands, ML voter, chatbot behaviour
def test_band_90_and_above_answers():
    d = classify("Which customers owe us the most?", None, AS_OF, use_llm=False)
    assert d.route == "answer" and d.confidence >= 0.90


def test_band_60_to_90_confirms_with_top_suggestions():
    d = classify("Where is most of our unbilled work sitting?", None, AS_OF, use_llm=False)
    assert d.route == "clarify" and d.confirm and 0.60 <= d.confidence < 0.90
    assert d.options[0]["question_id"] in ("BIL-006", "BIL-001") and 1 <= len(d.options) <= 3


def test_band_below_60_asks_to_rephrase_without_suggestions():
    d = classify("How are we doing?", None, AS_OF, use_llm=False)
    assert d.route == "unsupported" and d.confidence < 0.60 and not d.options and "rephrase" in d.message
    r = service.ask("How are we doing?", "t-rephrase", CEO, log_it=False)
    assert r["kind"] == "unsupported" and r["suggestions"] == []


def test_ml_encoder_fallback_chain(monkeypatch):
    from app import config
    from app.classifier import ml
    class Broken:
        name = "model2vec"
        def __init__(self):
            raise OSError("download blocked")
    monkeypatch.setattr(ml, "_Model2Vec", Broken)
    monkeypatch.setattr(config, "ML_ENCODER", "model2vec")
    enc, errors = ml._load_encoder()
    assert enc.name in ("fastembed", "lsa") and any("download blocked" in e for e in errors)


def test_ml_classifier_with_any_encoder():
    from app.classifier.ml import IntentClassifier, _Lsa
    clf = IntentClassifier(encoder=_Lsa())
    p = clf.proba("how much work has not been invoiced yet")
    assert max(p, key=p.get) == "BIL-001" and abs(sum(p.values()) - 1) < 1e-6


def test_typo_tolerance_fixes_misspelt_business_words_only():
    from app.classifier.rules import _compiled
    from app.classifier.text import normalize
    _compiled()
    assert normalize("which deals are uderselling?") == "which deals are underselling"
    assert normalize("revnue this quater") == "revenue this quarter"
    assert normalize("invocies overdue") == "invoices overdue"
    assert normalize("How healthy is our pipeline at the moment?").endswith("at the moment")  # real word kept


def test_losing_deals_wording_routes_to_slip():
    from datetime import date
    from app.classifier.router import classify
    for q in ["What's the value of deals we might lose?", "which deals are uderselling?", "deals we could lose"]:
        d = classify(q, None, date(2026, 11, 29))
        assert d.question_id == "SAL-003" and d.route in ("answer", "clarify"), q


def test_plain_lookups_with_filters_are_answered_directly():
    for q, qid in [("Pipeline for Data & AI", "SAL-001"), ("Revenue in the UK this quarter", "REV-001"),
                   ("What's our unbilled amount?", "BIL-001")]:
        d = classify(q, None, AS_OF, use_llm=False)
        assert d.route == "answer" and d.question_id == qid, q


def test_specific_wording_beats_plain_lookup():
    assert classify("Revenue split by geography", None, AS_OF, use_llm=False).question_id == "REV-005"
    assert classify("List the top deals", None, AS_OF, use_llm=False).question_id == "SAL-004"
    assert classify("What will revenue be next quarter?", None, AS_OF, use_llm=False).route == "unsupported"