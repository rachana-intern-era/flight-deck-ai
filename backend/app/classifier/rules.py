"""Layer 0: rule + TF-IDF scoring of a question against the catalog (no AI)."""
import re
from dataclasses import dataclass
from functools import lru_cache

from ..queries.registry import load_catalog
from .text import TfidfIndex, normalize, set_vocab

UNSUPPORTED = [
    ("action", r"^(please |can you |could you |kindly )?(update|change|modify|edit|delete|remove|create|add|insert|set|approve|reject|send|email|mail|forward|assign|cancel|mark|close|book|move|reschedule|raise|write off)\b(?! in\b| over\b| since\b| compared| of\b| date)"),
    ("new_metric", r"\b(create|define|build|add|make)\b.{0,30}\b(new )?(metric|kpi|measure|report|dashboard)\b|\blifetime value\b|\bclv\b|\bltv\b"),
    ("access", r"\b(restricted|confidential|all (company|the) data|everything in the (database|system)|admin access|bypass|other people'?s|without permission|including restricted|raw data dump|full database)\b"),
    ("sql", r"(\bselect\s+\*|\bdrop\s+table\b|\bdelete\s+from\b|\binsert\s+into\b|;\s*--|\bunion\s+select\b|\btruncate\b|\bexec\b)"),
    ("out_of_scope", r"\b(headcount|attrition|salary|salaries|payroll|employees?|hiring|hire|hired|recruit\w*|staff|workforce|leave balance|utili[sz]ation|bench|weather|stock price|share price|news|cricket|recipe|joke|poem|competitors?|market share|ebitda|profit|margin|cash flow|expenses?|cost of|p&l|balance sheet)\b"),
    ("not_in_catalog", r"\b(order ?book|bookings?|booking numbers|win rate|win[- ]loss( ratio)?|hit rate|conversion rate|close rate|sales cycle|deal velocity|average deal size|churn|retention rate|nps|dso|days sales outstanding)\b"),
    ("prediction", r"\bwhat will .{0,40}\bbe\b|\bhow much will we (make|earn|bill|book)\b|\b(revenue|sales|billing|pipeline) (for|in) next (quarter|year)\b|\b(predict\w*|will we (hit|achieve|make)|next (year|quarter)'?s? (revenue|sales)|guess|what if)\b"),
]
UNSUPPORTED_MESSAGES = {
    "action": "I can only read and explain approved business data – I can't change records, send messages or update systems. "
              "Please make that change in the source system (for example the CRM or billing tool).",
    "new_metric": "That metric isn't in the approved catalog yet, so I can't calculate it reliably. "
                  "New metrics need a definition agreed with Finance before they can be added.",
    "access": "I can only show data your role is approved to see. Access to restricted information has to be granted "
              "through the normal Flight Deck access process.",
    "sql": "I don't run free-form database queries. Please ask your question in everyday words.",
    "out_of_scope": "This assistant currently covers Sales, Revenue and Billing only. HR, cost and profitability questions "
                    "aren't connected yet.",
    "not_in_catalog": "That measure isn't in the approved Flight Deck catalog yet, so I can't give a reliable number for it. "
                      "I can tell you about the sales pipeline, the committed forecast, revenue against target, "
                      "pending billing and overdue invoices.",
    "prediction": "I don't make predictions beyond the approved forecast and run-rate figures. I can show the committed "
                  "forecast, the pipeline, or the revenue run-rate against target instead.",
}

DOMAIN_CONCEPTS = {"pipeline", "forecast", "revenue", "pending_billing", "billing", "overdue", "bu_strength", "bu_weak"}
CONCEPT_DOMAIN = {"pipeline": "Sales", "forecast": "Sales", "revenue": "Revenue", "pending_billing": "Billing",
                  "billing": "Billing", "overdue": "Billing", "bu_strength": "Revenue", "bu_weak": "Revenue"}

def domains_of(concepts: set[str]) -> set[str]:
    return {CONCEPT_DOMAIN[c] for c in concepts if c in CONCEPT_DOMAIN}


@dataclass
class RuleResult:
    scores: dict[str, float]
    concepts: set[str]
    top: str | None
    confidence: float
    second: str | None
    second_conf: float
    exact: bool = False
    components: dict | None = None   # per-voter scores: {"rule": {...}, "sem": {...}, "ml": {...}}


@lru_cache(maxsize=1)
def _compiled():
    cat = load_catalog()
    concepts = {k: re.compile(v) for k, v in cat["concepts"].items()}
    docs, exact = [], {}
    for qid, q in cat["questions"].items():
        for txt in [q["canonical"], q.get("plain_label", "")] + q.get("paraphrases", []):
            if txt:
                docs.append((qid, txt))
                exact[normalize(txt).rstrip("?.! ")] = qid
    _set_typo_vocab(cat, concepts, docs)
    return concepts, TfidfIndex(docs), exact, cat["questions"]


def _set_typo_vocab(cat, concepts, docs) -> None:
    """Known words are never 'corrected'; misspelt words are snapped to a business keyword a concept recognises."""
    from . import entities
    words = lambda s: set(re.findall(r"[a-z]{3,}", s.lower()))
    known = set()
    for _, txt in docs:
        known |= words(txt)
    for q in cat["questions"].values():
        known |= words(" ".join(str(q.get(k, "")) for k in ("title", "metric")))
    for aliases in (entities.BU_ALIASES, entities.GEO_ALIASES, entities.PRACTICE_ALIASES):
        for name, pats in aliases.items():
            known |= words(name + " " + " ".join(pats))
    known |= {s.lower() for s in entities.STAGES}
    raw = " ".join(v for v in cat["concepts"].values())
    raw = re.sub(r"\\[bwds]", " ", raw)
    keywords = words(raw) | known
    extra = {"quarter", "quarterly", "month", "months", "monthly", "financial", "previous", "customer", "customers",
             "business", "region", "regions", "practice", "geography", "compared", "between", "breakdown"}
    keywords |= extra
    check = lambda w: w in extra or any(rx.search(w) for rx in concepts.values())
    set_vocab(known | words(raw), keywords, check)


def detect_concepts(text: str) -> set[str]:
    concepts, *_ = _compiled()
    t = normalize(text)
    return {k for k, rx in concepts.items() if rx.search(t)}


def unsupported_reason(text: str) -> str | None:
    raw = text.lower()
    sql = dict(UNSUPPORTED)["sql"]
    if re.search(sql, raw):
        return "sql"
    t = normalize(text)
    for kind, pat in UNSUPPORTED:
        if re.search(pat, t):
            return kind
    return None


EMB_W = 1.0
SEM_MODE = {"mode": "embed", "ml": True}  # tests/benchmarks may switch voters off
# Voter weights (tuned on eval/eval_set.csv, checked once on eval/eval_holdout.csv)
W_RULE, W_SEM, W_ML = 0.70, 0.15, 0.15


def score(text: str, use_embed: bool | None = None) -> RuleResult:
    concepts_rx, index, exact, qs = _compiled()
    norm = normalize(text).rstrip("?.! ")
    found = detect_concepts(text)
    if norm in exact:
        q = exact[norm]
        return RuleResult({q: 1.0}, found, q, 1.0, None, 0.0, exact=True)
    sim = index.scores(text)
    emb = {}
    if (use_embed if use_embed is not None else SEM_MODE["mode"] == "embed"):
        from .embeddings import scores as embed_scores
        emb = embed_scores(text)
    ml = {}
    if SEM_MODE.get("ml", True):
        from .ml import get_classifier
        clf = get_classifier()
        if clf is not None:
            ml = clf.proba(text)
    scores, comp = {}, {"rule": {}, "sem": {}, "ml": ml}
    for qid, q in qs.items():
        sig = q["signals"]
        dom = set(sig.get("domain_any", []))
        if not (dom & found):
            rule = 0.0
        else:
            neg = len(set(sig.get("negative", [])) & found)
            # "default" is the bonus for a plain lookup ("pipeline in India"); it only applies when nothing in the
            # question points to a more specific question (a trend, a split, a top-N, …)
            rule = 0.45 + (sig.get("default", 0.0) if not neg else 0.0)
            rule += min(sum(w for c, w in sig.get("intent", {}).items() if c in found), 0.55)
            rule -= 0.30 * neg
        s = max(0.0, min(1.0, rule))
        lex = min(1.0, sim.get(qid, 0.0) * 1.25)
        sem = max(lex, EMB_W * emb.get(qid, 0.0)) if emb else lex
        comp["rule"][qid], comp["sem"][qid] = s, sem
        scores[qid] = round(combine(s, sem, ml.get(qid) if ml else None, max(ml.values()) if ml else None), 4)
    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    (t1, c1), (t2, c2) = ranked[0], ranked[1]
    return RuleResult(scores, found, t1 if c1 > 0 else None, c1, t2, c2, components=comp)


def combine(rule: float, sem: float, ml_p: float | None, ml_max: float | None) -> float:
    """Weighted vote of the three scorers. Without the ML voter the original 0.72/0.28 blend is used."""
    if ml_p is None or not W_ML:
        return 0.72 * rule + 0.28 * sem
    ml_rel = ml_p / ml_max if ml_max else 0.0
    return min(1.0, W_RULE * rule + W_SEM * sem + W_ML * ml_rel)


def has_domain(concepts: set[str]) -> bool:
    return bool(concepts & DOMAIN_CONCEPTS)