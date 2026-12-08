"""Text normalisation and a tiny dependency-free TF-IDF index (Layer 0 semantic matching)."""
import difflib
import math
import re
from collections import Counter
from functools import lru_cache

SYNONYMS = [  # applied to lower-cased text before matching
    (r"\bb\.?u\.?s\b", "business units"), (r"\bbu\b", "business unit"), (r"\bbus\b", "business units"),
    (r"\bq-?o-?q\b", "quarter on quarter"), (r"\bqtr\b", "quarter"), (r"\brev\b", "revenue"),
    (r"\boppty\b|\boppties\b|\bopps?\b", "opportunities"), (r"\ba/?r\b", "receivables"),
    (r"\bwhat's\b", "what is"), (r"\bhow's\b", "how is"), (r"\bwho's\b", "who is"), (r"\bit's\b", "it is"),
    (r"\bdon't\b", "do not"), (r"\bwon't\b", "will not"), (r"\bcan't\b", "cannot"), (r"n't\b", " not"), (r"&", " and "), (r"\bvs\.?\b", "versus"),
    (r"\bmn\b", "million"), (r"\bcr\b", "crore"),
]
STOP = set("""a an the of for to in on at by is are was were be been our we us me my i you your please
show tell give can could would will do does did what which how much many with and or this that it its
there here have has had get let any all some just now so about from as into over than then""".split())
NUMWORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
            "ten": 10, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "sixty": 60, "ninety": 90}


# Typo tolerance: words the classifier knows (catalog wording, entity names) are left alone; any other word of
# 6+ letters is snapped to the closest business keyword if it is at least 84% similar ("uderselling" ->
# "underselling", "invocies" -> "invoices"). Set once by rules._compiled() from catalog.yaml.
_VOCAB = {"known": frozenset(), "keywords": (), "check": None}


def set_vocab(known: set[str], keywords: set[str], check) -> None:
    _VOCAB.update(known=frozenset(known) | frozenset(STOP), keywords=tuple(sorted(keywords)), check=check)
    _fix_word.cache_clear()


@lru_cache(maxsize=4096)
def _fix_word(w: str) -> str:
    if len(w) < 6 or not w.isalpha() or w in _VOCAB["known"] or not _VOCAB["keywords"]:
        return w
    for cand in difflib.get_close_matches(w, _VOCAB["keywords"], n=5, cutoff=0.84):
        if abs(len(cand) - len(w)) > 1:  # a typo adds, drops or swaps a letter; "moment" is not "movement"
            continue
        if _VOCAB["check"] is None or _VOCAB["check"](cand):  # only accept words that a business concept recognises
            return cand
    return w


def fix_typos(t: str) -> str:
    return " ".join(_fix_word(w) for w in t.split(" ")) if _VOCAB["keywords"] else t


def normalize(text: str) -> str:
    t = text.lower().strip()
    t = t.replace("’", "'").replace("–", "-")
    for pat, rep in SYNONYMS:
        t = re.sub(pat, rep, t)
    t = re.sub(r"[^\w\s%+\-'.]", " ", t)
    t = re.sub(r"(?<!\d)\.(?!\d)", " ", t)
    return fix_typos(re.sub(r"\s+", " ", t).strip())


def stem(w: str) -> str:
    for suf in ("ings", "ing", "ies", "ied", "ed", "es", "s", "ly"):
        if len(w) > len(suf) + 3 and w.endswith(suf):
            return w[: -len(suf)] + ("y" if suf in ("ies", "ied") else "")
    return w


def tokens(text: str) -> list[str]:
    ws = [stem(w) for w in re.findall(r"[a-z0-9%]+", normalize(text)) if w not in STOP]
    return ws + [f"{a}_{b}" for a, b in zip(ws, ws[1:])]


class TfidfIndex:
    def __init__(self, docs: list[tuple[str, str]]):
        """docs = [(label, text)]"""
        self.labels = [d[0] for d in docs]
        toks = [tokens(d[1]) for d in docs]
        df = Counter(t for ts in toks for t in set(ts))
        n = len(docs)
        self.idf = {t: math.log((1 + n) / (1 + c)) + 1 for t, c in df.items()}
        self.vecs = [self._vec(ts) for ts in toks]

    def _vec(self, ts):
        c = Counter(ts)
        v = {t: (1 + math.log(f)) * self.idf.get(t, 0.0) for t, f in c.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {t: x / norm for t, x in v.items()}

    def scores(self, text: str) -> dict[str, float]:
        q = self._vec(tokens(text))
        best: dict[str, float] = {}
        for lbl, v in zip(self.labels, self.vecs):
            s = sum(q[t] * v.get(t, 0.0) for t in q)
            if s > best.get(lbl, 0.0):
                best[lbl] = s
        return best