"""Layer 3: evidence-grounded AI interpretation, with a guard against invented numbers
and a deterministic facts-only fallback when Llama 3 is unavailable."""
import hashlib
import re
import threading
from collections import OrderedDict

from . import config
from .fmt import inr
from .llm.prompts import INTERPRET_SYSTEM, evidence_to_text, interpret_user
from .llm.provider import LLMUnavailable, get_llm, parse_json

PCT_KEYS = ("pct", "share", "achievement", "percent")
INT_KEYS = ("count", "deals", "items", "invoices", "days", "oldest", "age", "n", "nc", "top_n", "rank")
NUM_RX = re.compile(r"(?<![\w.])[-−]?₹?\s?(\d+(?:,\d{2,3})*(?:\.\d+)?)\s*(cr\b|crore|lakhs?|l\b|%|days?)?", re.I)


def fmt_value(v: float, key: str) -> str | float:
    k = key.lower()
    if any(p in k for p in PCT_KEYS):
        return f"{v:.1f}%"
    if any(k == p or k.endswith("_" + p) or k.startswith(p) for p in INT_KEYS):
        return round(v)
    if abs(v) >= 1e5:
        return inr(v, 2)
    return round(v, 2)


def _numbers(text: str) -> list[tuple[float, str]]:
    out = []
    for m in NUM_RX.finditer(text):
        val = float(m.group(1).replace(",", ""))
        unit = (m.group(2) or "").lower()
        if unit.startswith("cr"):
            out.append((val * 1e7, "inr"))
        elif unit.startswith("l"):
            out.append((val * 1e5, "inr"))
        elif unit == "%":
            out.append((val, "pct"))
        else:
            out.append((val, "num"))
    return out


def _supported(stmt: str, allowed: list[tuple[float, str]]) -> bool:
    for val, unit in _numbers(stmt):
        if unit == "num" and (val <= 12 or 2020 <= val <= 2035):
            continue  # small counts, years
        ok = False
        for a, au in allowed:
            if unit == "inr" and au == "inr" and abs(a - val) <= max(0.06e7 if val >= 1e7 else 0.6e5, 0.02 * abs(a)):
                ok = True
            elif unit == "pct" and au in ("pct", "num") and abs(abs(a) - abs(val)) <= 0.6:
                ok = True
            elif unit == "num" and abs(a - val) <= max(0.5, 0.01 * abs(a)):
                ok = True
            if ok:
                break
        if not ok:
            return False
    return True


def _clean_list(items, allowed, cap) -> tuple[list[str], int]:
    kept, removed = [], 0
    for s in (items or [])[:cap]:
        if not isinstance(s, str) or not s.strip():
            continue
        s = s.strip().lstrip("-•* ").strip()
        if _supported(s, allowed):
            kept.append(s)
        else:
            removed += 1
    return kept, removed


def rule_based(result: dict, reason: str = "") -> dict:
    """Deterministic explanation built only from measured insights (used when AI is unavailable)."""
    ins = result.get("insights", [])
    order = {"bad": 0, "warn": 1, "info": 2, "good": 3}
    facts = [i["text"] for i in sorted(ins, key=lambda i: order.get(i["tone"], 2))][:4]
    steps = []
    dom = result.get("domain")
    if dom == "Billing":
        steps = ["Ask the business unit delivery and finance leads to clear the largest items first.",
                 "Review the oldest items in the table with the account owners this week."]
    elif dom == "Revenue":
        steps = ["Review the largest declining customers with their account owners.",
                 "Check whether lost revenue is covered by open pipeline for the same customers."]
    elif dom == "Sales":
        steps = ["Review the flagged deals with their owners in the next pipeline call.",
                 "Confirm close dates and next steps for the largest deals."]
    return {"summary": result.get("headline", ""), "facts": facts, "possible_reasons": [],
            "next_steps": steps, "data_needed": ["Account-owner commentary to confirm the reasons behind these numbers."],
            "generated_by": "rules", "model": None, "removed_statements": 0,
            "note": reason or "AI explanation is unavailable right now, so this summary uses measured facts only."}


_cache: "OrderedDict[str, dict]" = OrderedDict()
_cache_lock = threading.Lock()


def _cache_get(key):
    with _cache_lock:
        if key in _cache:
            _cache.move_to_end(key)
            return dict(_cache[key])
    return None


def _cache_put(key, value):
    with _cache_lock:
        _cache[key] = dict(value)
        while len(_cache) > config.EXPLANATION_CACHE_SIZE:
            _cache.popitem(last=False)


def interpret(question: str, result: dict, extra_evidence: dict | None = None) -> tuple[dict, object]:
    """Returns (explanation, LLMResult|None). Identical evidence is answered from cache (no model call):
    the numbers come from approved queries, so the same evidence always deserves the same explanation."""
    evidence = dict(result.get("evidence", {}))
    if extra_evidence:
        evidence["additional_breakdowns"] = extra_evidence
    ev_text = evidence_to_text(evidence, fmt_value, config.EVIDENCE_MAX_CHARS)
    key = hashlib.sha256(f"{result.get('question_id')}|{result.get('source', {}).get('as_of')}|{ev_text}".encode()).hexdigest()
    hit = _cache_get(key)
    if hit:
        hit.update({"cached": True, "attempts": []})
        return hit, None
    allowed = _numbers(ev_text) + _numbers(result.get("headline", "")) + \
        [n for i in result.get("insights", []) for n in _numbers(i["text"])]
    msgs = [{"role": "system", "content": INTERPRET_SYSTEM},
            {"role": "user", "content": interpret_user(question, result.get("title", ""), result.get("headline", ""), ev_text)}]

    def validate(text):
        d = parse_json(text)
        if not isinstance(d, dict) or not d.get("summary"):
            raise ValueError("missing summary")
        return d

    try:
        llm_res, d = get_llm().complete(msgs, json_mode=True, max_tokens=config.INTERPRET_MAX_TOKENS,
                                                   validate=validate)
    except LLMUnavailable as exc:
        out = rule_based(result)
        out["attempts"] = exc.attempts
        return out, None
    removed = 0
    summary = str(d.get("summary", "")).strip()
    if not _supported(summary, allowed):
        summary, removed = result.get("headline", ""), 1
    facts, r1 = _clean_list(d.get("facts"), allowed, 3)
    reasons, r2 = _clean_list(d.get("possible_reasons"), allowed, 2)
    steps, r3 = _clean_list(d.get("next_steps"), allowed, 2)
    needed, r4 = _clean_list(d.get("data_needed"), allowed, 1)
    if len(facts) < 2:  # top up with measured insights (deterministic, always true)
        order = {"bad": 0, "warn": 1, "info": 2, "good": 3}
        for i in sorted(result.get("insights", []), key=lambda i: order.get(i["tone"], 2)):
            if len(facts) >= 3:
                break
            if i["text"] not in facts:
                facts.append(i["text"])
    reasons = [r if re.match(r"(?i)(possibly|this may|it may|may be|perhaps|one possible|it could|could be)", r)
               else f"Possibly: {r[0].lower() + r[1:]}" for r in reasons]
    out = {"summary": summary, "facts": facts, "possible_reasons": reasons, "next_steps": steps,
           "data_needed": needed, "generated_by": "ai", "model": llm_res.model,
           "removed_statements": removed + r1 + r2 + r3 + r4, "attempts": llm_res.attempts, "cached": False}
    _cache_put(key, out)
    return out, llm_res
