"""Layer 0 semantic matching with embeddings.

Default provider = "lsa": Latent Semantic Analysis (TF-IDF -> truncated SVD) built with numpy
from the catalog's own questions and paraphrases. Dense vectors, no model download, ~1 ms per
question on a laptop CPU. Works on networks where model downloads are blocked.

Optional provider = "ollama": any Ollama embedding model (e.g. nomic-embed-text, or
hf.co/nomic-ai/nomic-embed-text-v1.5-GGUF:Q4_K_M) via /api/embed. Set EMBEDDING_PROVIDER=ollama.

Catalog vectors are written to the `catalog_embeddings` table in PostgreSQL so they can be inspected
and reused. With ~130 vectors the nearest-neighbour search itself runs in memory (faster than a DB
round-trip); move it to pgvector when the catalog grows to thousands of questions.
"""
import logging
import threading
import time

import httpx
import numpy as np

from .. import config
from ..queries.registry import questions
from .text import normalize, tokens

log = logging.getLogger("flightdeck.embeddings")


def _features(text: str) -> list[str]:
    t = normalize(text)
    feats = tokens(text)
    for w in t.split():  # character 4-grams make it tolerant of typos ("pipline", "reveune")
        w = f"#{w}#"
        feats += [f"c:{w[i:i + 4]}" for i in range(max(1, len(w) - 3))]
    return feats


def catalog_texts() -> list[tuple[str, str]]:
    out = []
    for qid, q in questions().items():
        for txt in [q["canonical"], q.get("plain_label", ""), q.get("title", "")] + q.get("paraphrases", []):
            if txt:
                out.append((qid, txt))
    return out


class LsaEmbedder:
    name = "lsa"

    def __init__(self, docs: list[tuple[str, str]], dims: int = 48):
        self.labels = [d[0] for d in docs]
        feats = [_features(d[1]) for d in docs]
        vocab = sorted({f for fs in feats for f in fs})
        self.index = {f: i for i, f in enumerate(vocab)}
        n = len(docs)
        df = np.zeros(len(vocab))
        for fs in feats:
            for f in set(fs):
                df[self.index[f]] += 1
        self.idf = np.log((1 + n) / (1 + df)) + 1
        X = np.vstack([self._tfidf(fs) for fs in feats])
        _, s, vt = np.linalg.svd(X, full_matrices=False)
        k = min(dims, len(s))
        self.proj = vt[:k].T                              # V_k  (terms x k)
        self.doc_vecs = self._norm(X @ self.proj)          # documents projected into concept space
        self.dims = k

    @staticmethod
    def _norm(m):
        d = np.linalg.norm(m, axis=-1, keepdims=True)
        d[d == 0] = 1
        return m / d

    def _tfidf(self, fs):
        v = np.zeros(len(self.index))
        for f in fs:
            i = self.index.get(f)
            if i is not None:
                v[i] += 1
        v = np.where(v > 0, 1 + np.log(np.maximum(v, 1)), 0) * self.idf
        n = np.linalg.norm(v)
        return v / n if n else v

    def embed(self, texts: list[str]) -> np.ndarray:
        return self._norm(np.vstack([self._tfidf(_features(t)) for t in texts]) @ self.proj)


class OllamaEmbedder:
    name = "ollama"

    def __init__(self, docs, model: str, base_url: str):
        self.model = model
        self.client = httpx.Client(base_url=base_url.rstrip("/"), timeout=60)
        self.labels = [d[0] for d in docs]
        self.doc_vecs = self.embed([d[1] for d in docs])
        self.dims = self.doc_vecs.shape[1]

    def embed(self, texts):
        r = self.client.post("/api/embed", json={"model": self.model, "input": texts})
        r.raise_for_status()
        m = np.array(r.json()["embeddings"], dtype=float)
        return m / np.linalg.norm(m, axis=1, keepdims=True)


_lock = threading.Lock()
_embedder = None


def _persist(emb, docs):
    """Store catalog vectors in PostgreSQL (table catalog_embeddings)."""
    try:
        from ..db import engine, session_scope
        from ..models import CatalogEmbedding
        CatalogEmbedding.__table__.create(engine, checkfirst=True)
        with session_scope() as s:
            s.query(CatalogEmbedding).filter(CatalogEmbedding.provider == emb.name).delete()
            for (qid, txt), vec in zip(docs, emb.doc_vecs):
                s.add(CatalogEmbedding(provider=emb.name, question_id=qid, text=txt, dims=int(emb.dims),
                                       embedding=[round(float(x), 6) for x in vec]))
    except Exception as exc:  # persistence is helpful, not required
        log.warning("could not store catalog embeddings: %s", exc)


def get_embedder():
    global _embedder
    with _lock:
        if _embedder is None:
            docs = catalog_texts()
            t0 = time.perf_counter()
            if config.EMBEDDING_PROVIDER == "ollama":
                try:
                    _embedder = OllamaEmbedder(docs, config.EMBEDDING_MODEL, config.OLLAMA_BASE_URL)
                except Exception as exc:
                    log.warning("Ollama embeddings unavailable (%s); using local LSA embeddings", exc)
            if _embedder is None:
                _embedder = LsaEmbedder(docs)
            log.info("Embedded %d catalog phrasings with %s (%d dims) in %.0f ms", len(docs), _embedder.name,
                     _embedder.dims, (time.perf_counter() - t0) * 1000)
            _persist(_embedder, docs)
        return _embedder


def scores(text: str) -> dict[str, float]:
    """Best cosine similarity per catalog question."""
    emb = get_embedder()
    sims = emb.doc_vecs @ emb.embed([text])[0]
    best: dict[str, float] = {}
    for lbl, s in zip(emb.labels, sims):
        if s > best.get(lbl, -1):
            best[lbl] = float(s)
    return best
