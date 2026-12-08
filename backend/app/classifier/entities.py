"""Entity, time-period and modifier extraction (pure Python, deterministic)."""
import re
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache

from .. import fiscal
from ..db import fetch_all
from .text import NUMWORDS, normalize

BU_ALIASES = {
    "Digital Engineering": [r"digital engineering", r"digital eng", r"\bde\b business unit", r"engineering (bu|business unit|division)"],
    "Cloud & Infrastructure": [r"cloud and infra\w*", r"cloud\s*/\s*infra\w*", r"\bcloud\b(?! migration)", r"\binfra(structure)?\b(?! practice)"],
    "Data & AI": [r"data and ai", r"data[- ]ai", r"\bd and a\b", r"data and analytics", r"\bdata ai\b"],
    "Enterprise Applications": [r"enterprise app\w*", r"\bea\b business unit", r"enterprise apps?"],
    "Cybersecurity": [r"cyber ?security", r"\bcyber\b", r"security (bu|business unit|division)"],
}
BU_CODES = {"DE": "Digital Engineering", "CI": "Cloud & Infrastructure", "DA": "Data & AI",
            "EA": "Enterprise Applications", "CS": "Cybersecurity"}
GEO_ALIASES = {
    "India": [r"\bindia\b", r"\bindian\b", r"\bdomestic\b"],
    "US": [r"\busa\b", r"\bu\.s\.(a\.)?", r"united states", r"\bamerica\b", r"\bamerican\b", r"north america",
           r"\b(in|for|and|versus|from|between|with|of) us\b(?! the)"],
    "UK": [r"\buk\b", r"\bu\.k\.", r"united kingdom", r"\bbritain\b", r"\bengland\b", r"\bbritish\b"],
    "Europe": [r"\beurope\b", r"\beuropean\b", r"\beu\b", r"\bcontinental\b"],
    "Middle East": [r"middle east", r"\bgcc\b", r"\buae\b", r"\bgulf\b", r"\bdubai\b", r"\bsaudi\b", r"\bmea\b"],
    "APAC": [r"\bapac\b", r"asia[- ]pacific", r"\basia\b", r"\baustralia\b", r"\bsingapore\b"],
}
PRACTICE_ALIASES = {
    "SAP Services": [r"\bsap\b"], "Salesforce Services": [r"salesforce"],
    "Quality Engineering": [r"quality engineering", r"\bqa\b", r"testing practice"],
    "Product Engineering": [r"product engineering"],
    "Cloud Migration": [r"cloud migration"], "Managed Infrastructure": [r"managed infra\w*"],
    "Analytics & BI": [r"analytics and bi", r"\bbi\b", r"business intelligence"],
    "AI/ML Solutions": [r"ai ?/ ?ml", r"\bai ml\b", r"machine learning", r"\bgenai\b"],
    "Security Operations": [r"security operations", r"\bsoc\b"], "Identity & Access": [r"identity", r"\biam\b"],
}
STAGES = ["Qualification", "Discovery", "Proposal", "Negotiation", "Contracting"]

GROUP_PATTERNS = {
    "bu": r"\b(by|per|each|which|what|across|split by|wise|between)\s+(the\s+)?(business units?|divisions?|units?|verticals?)\b|business unit[- ]wise|\bwhich (business unit|division|unit)\b",
    "customer": r"\b(by|per|each|which|what|across|top)\s+(the\s+)?(\d+\s+)?(customers?|clients?|accounts?)\b|\b(largest|biggest|key|main|major|top)\s+(\d+\s+)?(customers?|clients?|accounts?)\b|customer[- ]wise|\bwho owes\b",
    "geography": r"\b(by|per|each|which|across)\s+(the\s+)?(geograph\w*|regions?|countr\w*|geos?|markets?|locations?)\b|region[- ]wise|geography[- ]wise",
    "practice": r"\b(by|per|each|which|across)\s+(the\s+)?practices?\b|practice[- ]wise",
    "stage": r"\b(by|per|each|which|across)\s+(the\s+)?(sales\s+)?stages?\b|stage[- ]wise",
    "owner": r"\b(by|per|each|which|across)\s+(the\s+)?(sales\s+)?(owners?|reps?|sales ?people|salesperson|account managers?|managers?)\b|\bwho owns\b",
    "blocker": r"\b(held up|hold[- ]?up|holding (it|this|them) up|blockers?|blocked|reasons? (it is|it's|they are)? ?not (been )?billed|why (has it|is it|are they) not (been )?billed|what is stopping|stuck)\b",
    "status": r"\bby status\b|\bstatus[- ]wise\b",
}


@dataclass
class Extracted:
    bu: list[str] = field(default_factory=list)
    geography: list[str] = field(default_factory=list)
    practice: list[str] = field(default_factory=list)
    customer: list[str] = field(default_factory=list)
    stage: list[str] = field(default_factory=list)
    period: dict | None = None
    period_is_baseline: bool = False
    top_n: int | None = None
    days: int | None = None
    group_by: str | None = None

    def params(self) -> dict:
        p = {}
        for k in ("bu", "geography", "practice", "customer", "stage"):
            if getattr(self, k):
                p[k] = getattr(self, k)
        if self.period and not self.period_is_baseline:
            p["period"] = self.period
        if self.top_n:
            p["top_n"] = self.top_n
        if self.days:
            p["days"] = self.days
        if self.group_by:
            p["group_by"] = self.group_by
        return p

    def any(self) -> bool:
        return bool(self.params())


@lru_cache(maxsize=1)
def _customers() -> list[tuple[str, list[str]]]:
    try:
        names = [r["name"] for r in fetch_all("select name from customers", {})]
    except Exception:
        names = []
    out = []
    first_words = {}
    for n in names:
        fw = n.split()[0].lower()
        first_words[fw] = first_words.get(fw, 0) + 1
    for n in names:
        pats = [re.escape(n.lower())]
        fw = n.split()[0].lower()
        if first_words[fw] == 1 and len(fw) > 3:
            pats.append(rf"\b{re.escape(fw)}\b")
        out.append((n, pats))
    return out


def _num(s: str) -> int | None:
    if s.isdigit():
        return int(s)
    return NUMWORDS.get(s)


def extract(raw: str, as_of: date) -> Extracted:
    t = normalize(raw)
    e = Extracted()
    for name, pats in BU_ALIASES.items():
        if any(re.search(p, t) for p in pats):
            e.bu.append(name)
    for code, name in BU_CODES.items():
        if re.search(rf"\b{code}\b", raw) and name not in e.bu:
            e.bu.append(name)
    for name, pats in GEO_ALIASES.items():
        if any(re.search(p, t) for p in pats):
            e.geography.append(name)
    if re.search(r"\bUS\b", raw) and "US" not in e.geography:
        e.geography.append("US")
    for name, pats in PRACTICE_ALIASES.items():
        if any(re.search(p, t) for p in pats):
            e.practice.append(name)
    if "Cloud Migration" in e.practice and "Cloud & Infrastructure" in e.bu and not re.search(r"cloud and infra", t):
        e.bu.remove("Cloud & Infrastructure")
    for name, pats in _customers():
        if any(re.search(p, t) for p in pats):
            e.customer.append(name)
    for s in STAGES:
        if re.search(rf"\b{s.lower()}\b", t):
            e.stage.append(s)

    # --- time period
    cur = fiscal.quarter_of(as_of)
    m = re.search(r"\b(last|past|previous|prior)\s+(\d+|three|six|nine|twelve)\s+months?\b", t)
    if m:
        e.period = {"type": "last_n_months", "n": _num(m.group(2)) or 6}
    elif re.search(r"\b(last|past) year\b|\blast 12 months\b", t) and re.search(r"trend|month|plot|graph|chart", t):
        e.period = {"type": "last_n_months", "n": 12}
    elif (m := re.search(r"\bq\s?([1-4])\b(?:\s*(?:of\s*)?(?:fy|financial year)?\s*'?(\d{2,4}))?", t)):
        q = int(m.group(1))
        fy = cur.fy
        if m.group(2):
            y = int(m.group(2))
            fy = 2000 + y if y < 100 else y
        elif fiscal.FiscalQuarter(fy, q).start > as_of:
            fy -= 1
        e.period = {"type": "quarter", "fy": fy, "q": q}
    elif re.search(r"\b(last|previous|prior|preceding) (quarter|qtr)\b", t):
        e.period = {"type": "previous_quarter"}
        if re.search(r"\b(with|versus|against|to|than|from|compared? (to|with)|since|over)\s+(the\s+)?(last|previous|prior|preceding) quarter", t):
            e.period_is_baseline = True
    elif re.search(r"\b(this|current) (quarter|qtr)\b|\bqtd\b|quarter to date", t):
        e.period = {"type": "current_quarter"}
    elif re.search(r"\b(last|previous|prior) (fy|financial year|fiscal year|year)\b", t):
        e.period = {"type": "previous_fy"}
    elif re.search(r"\b(this|current) (fy|financial year|fiscal year|year)\b|\bytd\b|year to date|so far this year", t):
        e.period = {"type": "fy", "fy": cur.fy}
    elif (m := re.search(r"\bfy\s?'?(\d{2,4})\b", t)):
        y = int(m.group(1))
        e.period = {"type": "fy", "fy": 2000 + y if y < 100 else y}

    # --- modifiers
    m = re.search(r"\btop\s*(\d+|ten|five|three|twenty|fifteen)\b", t) or \
        re.search(r"\b(\d+|ten|five|three|twenty|fifteen)\s+(biggest|largest|top|highest|largest)\b", t)
    if m:
        e.top_n = _num(m.group(1))
    m = re.search(r"\b(more than|over|older than|above|greater than|beyond|>)\s*(\d+|thirty|sixty|ninety)\s*\+?\s*days?\b", t) or \
        re.search(r"\b(\d+)\s*\+\s*days?\b", t)
    if m:
        e.days = _num(m.groups()[-1])
    elif re.search(r"\b(over|more than) (three|3) months\b", t):
        e.days = 90
    for dim, pat in GROUP_PATTERNS.items():
        if re.search(pat, t):
            e.group_by = dim
            break
    return e
