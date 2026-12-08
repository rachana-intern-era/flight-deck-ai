"""Hybrid router.

Order of decisions (cheapest first):
  0a. Guardrails   – unsupported actions, SQL, restricted data, out-of-scope topics (regex)
  0b. Follow-ups   – resolve "why?", "by customer", "what about India?" from conversation context
  0c. Exact match  – canonical question or known paraphrase
  0d. Rules+TF-IDF – concept scoring against catalog signals
  1.  Llama 3 (Ollama) – only when the local classifier is unsure; picks an approved question ID (never SQL)
  2.  Clarify      – when still unsure, offer the closest approved questions as buttons
"""
import re
import time
from dataclasses import dataclass, field

from .. import config
from ..llm.prompts import CLASSIFY_SYSTEM, classify_user
from ..llm.provider import LLMUnavailable, get_llm, parse_json
from ..queries.registry import questions
from .entities import extract
from .rules import UNSUPPORTED_MESSAGES, detect_concepts, domains_of, has_domain, score, unsupported_reason
from .text import normalize

FILTER_KEYS = ("bu", "geography", "practice", "customer", "stage", "period")
FOLLOWUP_HINT = re.compile(r"^(and|what about|how about|same|also|now|then|ok|okay|only|just)\b|\b(it|that|those|these|them|they|its|their)\b|\bthis\b(?! (quarter|year|month|fy|financial|fiscal|week))")


@dataclass
class Decision:
    route: str                 # answer | explain | clarify | unsupported
    layer: str                 # L0_guard | L0_followup | L0_exact | L0_rules | L1_llm | L0_direct
    question_id: str | None = None
    params: dict = field(default_factory=dict)
    confidence: float = 0.0
    message: str | None = None
    options: list = field(default_factory=list)
    llm: object = None
    llm_attempts: list = field(default_factory=list)
    classify_ms: float = 0.0
    reason: str = ""
    candidates: list = field(default_factory=list)
    confirm: bool = False          # True = "Did you mean …?" shown because confidence < CONFIRM_BELOW


def _carry(last_params: dict) -> dict:
    return {k: v for k, v in (last_params or {}).items() if k in FILTER_KEYS}


def _option(qid: str, params: dict | None = None) -> dict:
    q = questions()[qid]
    return {"label": q.get("plain_label") or q["canonical"], "question_id": qid, "params": params or {}}


def resolve_followup(text: str, ents, concepts: set, last: dict) -> Decision | None:
    qs = questions()
    lq = qs[last["question_id"]]
    rel = lq.get("related", {})
    lp = dict(last.get("params") or {})
    t = normalize(text)
    new_ents = {k: v for k, v in ents.params().items() if k in FILTER_KEYS}

    def to(qid, params, reason):
        return Decision("answer", "L0_followup", qid, params, 0.9, reason=reason)

    if ents.group_by == "blocker" and lq["domain"] == "Billing" and "blocker" in lq.get("drilldown_dims", []):
        return to(lq["id"], {**lp, "group_by": "blocker"}, "follow-up: breakdown by reason")
    if "why" in concepts or re.search(r"\b(explain|so high|so low|so big|reason|how come)\b", t):
        tgt = rel.get("explain")
        if tgt and tgt != lq["id"] and qs[tgt]["intent"] == "Explanation":
            return to(tgt, {**_carry(lp), **new_ents}, "follow-up: explanation question")
        return Decision("explain", "L0_followup", lq["id"], lp, 0.9, reason="follow-up: explain previous answer")
    if ("compare" in concepts or ents.period_is_baseline) and rel.get("compare") and rel["compare"] != lq["id"]:
        p = {**_carry(lp), **new_ents}
        if ents.period_is_baseline or (p.get("period") or {}).get("type") == "previous_quarter" and not new_ents.get("period"):
            p.pop("period", None)
        return to(rel["compare"], p, "follow-up: comparison")
    if "trend" in concepts and rel.get("trend") and rel["trend"] != lq["id"]:
        return to(rel["trend"], {**_carry(lp), **new_ents}, "follow-up: trend")
    if "target" in concepts and rel.get("target"):
        return to(rel["target"], {**_carry(lp), **new_ents}, "follow-up: target")
    if ents.top_n:
        if lq["handler"] in ("top_deals", "overdue_by_customer", "revenue_contribution"):
            return to(lq["id"], {**lp, "top_n": ents.top_n}, "follow-up: top N")
        if rel.get("rank"):
            return to(rel["rank"], {**_carry(lp), "top_n": ents.top_n}, "follow-up: ranking")
    if ents.days and lq["handler"] == "long_pending_invoices":
        return to(lq["id"], {**lp, "days": ents.days}, "follow-up: ageing threshold")
    if ents.group_by:
        return to(lq["id"], {**lp, **new_ents, "group_by": ents.group_by}, "follow-up: breakdown")
    if "superlative" in concepts and ("bu" in concepts or "customer" in concepts):
        gb = "bu" if "bu" in concepts else "customer"
        return to(lq["id"], {**lp, **new_ents, "group_by": gb}, "follow-up: breakdown")
    if new_ents:
        p = {**lp, **new_ents}
        return to(lq["id"], p, "follow-up: new filter")
    if ents.days:
        return to("BIL-005", {"days": ents.days}, "follow-up: ageing threshold")
    return None


def _llm_classify(text: str, last_q: str | None):
    qs = questions()
    ctx = qs[last_q]["canonical"] if last_q else None
    msgs = [{"role": "system", "content": CLASSIFY_SYSTEM},
            {"role": "user", "content": classify_user(text, qs, ctx)}]

    def validate(txt):
        d = parse_json(txt)
        qid = str(d.get("question_id", "NONE")).strip().upper()
        if qid != "NONE" and qid not in qs:
            raise ValueError(f"model returned unknown id {qid}")
        d["question_id"] = qid
        d["alternatives"] = [a for a in d.get("alternatives", []) or [] if a in qs]
        try:
            d["confidence"] = float(d.get("confidence", 0))
        except (TypeError, ValueError):
            d["confidence"] = 0.0
        return d
    return get_llm().complete(msgs, json_mode=True, timeout=config.LLM_CLASSIFY_TIMEOUT_S, max_tokens=120,
                                          validate=validate)


def classify(text: str, last: dict | None, as_of, use_llm: bool | None = None, use_rules: bool = True) -> Decision:
    if use_llm is None:
        use_llm = config.LLM_ROUTING  # off by default: Llama only writes explanations
    t0 = time.perf_counter()
    d = _classify(text, last, as_of, use_llm, use_rules)
    d = confirm_if_unsure(d, text)
    d.classify_ms = round((time.perf_counter() - t0) * 1000, 2) - (d.llm.latency_ms if d.llm else 0)
    return d


def confirm_decision(qid: str, params: dict, conf: float, layer: str, ranked_ids: list, reason: str) -> Decision:
    """ "I'm about 82% sure you mean …" with the best match first and up to two other suggestions."""
    qs = questions()
    others = [q for q in ranked_ids if q != qid][:2]
    best = _option(qid, params)
    best["label"] = f"Yes – {best['label']}"
    return Decision("clarify", layer, qid, params, conf,
                    message=f"I'm about {int(conf * 100)}% sure you mean “{qs[qid]['canonical']}” Is that right?",
                    options=[best] + [_option(q, params) for q in others], reason=reason,
                    candidates=[qid] + others, confirm=True)


def confirm_if_unsure(d: Decision, text: str) -> Decision:
    """User-side confirmation: when the match is less than CONFIRM_BELOW (default 90 %) certain,
    ask "Did you mean …?" with the best match first, instead of answering straight away."""
    if (d.route != "answer" or not d.question_id or config.CONFIRM_BELOW <= 0
            or d.confidence >= config.CONFIRM_BELOW or d.layer in ("L0_exact", "L0_direct", "L0_followup")):
        return d
    ranked = [q for q, sc in sorted(score(text).scores.items(), key=lambda kv: -kv[1]) if sc >= config.CONFIDENCE_MIN]
    dd = confirm_decision(d.question_id, d.params, d.confidence, d.layer, ranked,
                          reason=f"confirm: confidence {d.confidence:.2f} below {config.CONFIRM_BELOW:.2f}")
    dd.llm, dd.llm_attempts = d.llm, d.llm_attempts
    return dd


def _classify(text: str, last: dict | None, as_of, use_llm: bool, use_rules: bool) -> Decision:
    qs = questions()
    kind = unsupported_reason(text)
    if kind:
        return Decision("unsupported", "L0_guard", message=UNSUPPORTED_MESSAGES[kind], confidence=1.0, reason=kind)
    ents = extract(text, as_of)
    concepts = detect_concepts(text)

    # --- follow-ups: text names no business domain, or refers back ("these deals") to the same domain
    same_domain_ref = bool(last and last.get("question_id") and FOLLOWUP_HINT.search(normalize(text))
                           and domains_of(concepts) <= {qs[last["question_id"]]["domain"]}
                           and (ents.group_by or "why" in concepts or ents.top_n or ents.days))
    if same_domain_ref:
        fd = resolve_followup(text, ents, concepts, last)
        if fd:
            return fd
    if not has_domain(concepts) and last and last.get("question_id") and not FOLLOWUP_HINT.search(normalize(text)):
        # a complete new question that just doesn't repeat the domain word ("Which units are behind target?")
        rr0 = score(text)
        lq = qs[last["question_id"]]
        if (use_rules and rr0.top and rr0.top != lq["id"] and rr0.confidence >= config.CONFIDENCE_DIRECT
                and rr0.confidence - rr0.second_conf >= config.AMBIGUITY_MARGIN
                and qs[rr0.top]["domain"] == lq["domain"] and rr0.top not in lq.get("related", {}).values()
                or (use_rules and rr0.top and rr0.top == lq.get("related", {}).get("target") and "target" in concepts)):
            return Decision("answer", "L0_rules", rr0.top, {**_carry(last.get("params")), **ents.params()},
                            rr0.confidence, reason="new question in same topic")
    if not has_domain(concepts):
        if last and last.get("question_id"):
            fd = resolve_followup(text, ents, concepts, last)
            if fd:
                return fd
            if use_llm is False or len(text.split()) <= 6:
                lq = qs[last["question_id"]]
                return Decision("clarify", "L0_followup", confidence=0.3,
                                message=f"I'm not sure what you'd like to know about “{lq['title'].lower()}”. Could you "
                                        "say a little more? For example “by customer”, “compare with last quarter” or “why?”.")
        elif FOLLOWUP_HINT.search(normalize(text)) or "why" in concepts:
            return Decision("clarify", "L0_followup", confidence=0.2,
                            message="I need a little more context. Could you ask the full question? For example, "
                                    "what you'd like to know about sales, revenue or billing.")

    # --- local classifier: regex rules + TF-IDF/LSA + trained embedding classifier (three voters)
    rr = score(text)
    params = ents.params()
    if use_rules and rr.exact:
        return Decision("answer", "L0_exact", rr.top, params, 1.0, reason="exact match")
    ranked = sorted(rr.scores.items(), key=lambda kv: -kv[1]) if use_rules else []
    margin = rr.confidence - rr.second_conf
    if use_rules and rr.top and rr.confidence >= config.CONFIRM_BELOW and margin >= config.AMBIGUITY_MARGIN:
        return Decision("answer", "L0_rules", rr.top, params, rr.confidence, reason="rules: 90% or more")
    if use_rules and rr.top and rr.confidence >= config.CONFIDENCE_DIRECT:
        return confirm_decision(rr.top, params, rr.confidence, "L0_rules",
                                [q for q, sc in ranked if sc >= config.CONFIDENCE_MIN],
                                reason=f"confirm: confidence {rr.confidence:.2f}" +
                                       ("" if rr.confidence < config.CONFIRM_BELOW else " but top-2 too close"))

    # --- below 60 %: optionally let Llama 3 try (LLM_ROUTING), otherwise ask the user to rephrase
    attempts = []
    if use_llm:
        try:
            llm_res, d = _llm_classify(text, (last or {}).get("question_id"))
            qid = d["question_id"]
            if qid != "NONE" and (d["confidence"] >= 0.5 or d.get("ambiguous")):
                if d.get("group_by") in ("bu", "customer", "geography", "practice", "stage", "owner") and "group_by" not in params:
                    params["group_by"] = d["group_by"]
                if d.get("ambiguous") or d["confidence"] < config.CONFIRM_BELOW:
                    dd = confirm_decision(qid, params, round(d["confidence"], 2), "L1_llm",
                                          list(dict.fromkeys([qid] + d.get("alternatives", []))), reason="llm: confirm")
                    dd.llm, dd.llm_attempts = llm_res, llm_res.attempts
                    return dd
                return Decision("answer", "L1_llm", qid, params, round(d["confidence"], 2), llm=llm_res,
                                llm_attempts=llm_res.attempts, reason=d.get("reason", "llm"))
            return Decision("unsupported", "L1_llm", confidence=d["confidence"], llm=llm_res, llm_attempts=llm_res.attempts,
                            message=REPHRASE, reason="llm: no approved match")
        except LLMUnavailable as exc:
            attempts = exc.attempts
    return Decision("unsupported", "L0_rules", confidence=rr.confidence, llm_attempts=attempts, message=REPHRASE,
                    reason=f"below {config.CONFIDENCE_DIRECT:.2f}: unclear or unsupported")


REPHRASE = ("I couldn't match that to a question I can answer reliably, so I won't guess a number. "
            "Could you rephrase it? It helps to say what you'd like to know about sales, revenue or billing.")
