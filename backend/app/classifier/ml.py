"""Trained intent classifier: sentence embeddings + logistic regression (the third "voter").

Encoder, tried in this order (set ML_ENCODER to choose):
  1. model2vec  – minishlab/potion-base-8M static embeddings (~30 MB, ~1 ms per question on CPU)
  2. fastembed  – BAAI/bge-small-en-v1.5 via ONNX Runtime (~67 MB, no PyTorch)
  3. lsa        – the local LSA embeddings (no download). Used automatically if 1 and 2 can't load,
                  e.g. when Hugging Face is blocked, so the app never breaks.

Both downloadable models come from Hugging Face once. On a network that blocks it, download the model
folder on another network and set ML_MODEL_PATH to that folder (both libraries load from a local path).

The classifier is trained at start-up on each catalog question's canonical wording, plain label, title
and paraphrases (about 7 phrasings per question; training takes well under a second).
"""
import logging
import threading
import time

import numpy as np

from .. import config
from .embeddings import catalog_texts, get_embedder

log = logging.getLogger("flightdeck.ml")


class _Model2Vec:
    name = "model2vec"

    def __init__(self):
        from model2vec import StaticModel
        self.model = StaticModel.from_pretrained(config.ML_MODEL_PATH or config.MODEL2VEC_MODEL)
        self.label = config.ML_MODEL_PATH or config.MODEL2VEC_MODEL

    def encode(self, texts):
        return np.asarray(self.model.encode(list(texts)), dtype=float)


class _FastEmbed:
    name = "fastembed"

    def __init__(self):
        from fastembed import TextEmbedding
        kw = {"model_name": config.FASTEMBED_MODEL}
        if config.ML_MODEL_PATH:
            kw["specific_model_path"] = config.ML_MODEL_PATH
        self.model = TextEmbedding(**kw)
        self.label = config.ML_MODEL_PATH or config.FASTEMBED_MODEL

    def encode(self, texts):
        return np.asarray(list(self.model.embed(list(texts))), dtype=float)


class _Lsa:
    name = "lsa"
    label = "local LSA (no download)"

    def encode(self, texts):
        return get_embedder().embed(list(texts))


def _load_encoder():
    order = {"model2vec": [_Model2Vec, _FastEmbed, _Lsa], "fastembed": [_FastEmbed, _Model2Vec, _Lsa],
             "lsa": [_Lsa]}.get(config.ML_ENCODER, [_Model2Vec, _FastEmbed, _Lsa])
    errors = []
    for cls in order:
        try:
            enc = cls()
            enc.encode(["warm up"])
            return enc, errors
        except Exception as exc:  # missing package, blocked download, bad path…
            errors.append(f"{cls.name}: {type(exc).__name__}: {str(exc)[:120]}")
            log.warning("encoder %s unavailable (%s); trying the next one", cls.name, exc)
    raise RuntimeError("no encoder available: " + "; ".join(errors))


class IntentClassifier:
    def __init__(self, encoder=None):
        from sklearn.linear_model import LogisticRegression
        t0 = time.perf_counter()
        self.errors = []
        if encoder is None:
            encoder, self.errors = _load_encoder()
        self.encoder = encoder
        docs = catalog_texts()
        self.labels = sorted({q for q, _ in docs})
        X = self._norm(self.encoder.encode([t for _, t in docs]))
        y = [q for q, _ in docs]
        self.clf = LogisticRegression(C=config.ML_C, max_iter=3000)
        self.clf.fit(X, y)
        self.n_examples = len(docs)
        self.train_ms = (time.perf_counter() - t0) * 1000
        log.info("Intent classifier: %s encoder, %d examples, trained in %.0f ms",
                 self.encoder.name, self.n_examples, self.train_ms)

    @staticmethod
    def _norm(m):
        m = np.asarray(m, dtype=float)
        n = np.linalg.norm(m, axis=1, keepdims=True)
        n[n == 0] = 1
        return m / n

    def proba(self, text: str) -> dict[str, float]:
        p = self.clf.predict_proba(self._norm(self.encoder.encode([text])))[0]
        return {str(q): float(v) for q, v in zip(self.clf.classes_, p)}

    def status(self) -> dict:
        return {"encoder": self.encoder.name, "model": getattr(self.encoder, "label", ""),
                "examples": self.n_examples, "train_ms": round(self.train_ms), "fallback_reasons": self.errors}


_lock = threading.Lock()
_clf: IntentClassifier | None = None


def get_classifier() -> IntentClassifier | None:
    """None when the ML voter is switched off (ML_ENABLED=false)."""
    global _clf
    if not config.ML_ENABLED:
        return None
    with _lock:
        if _clf is None:
            _clf = IntentClassifier()
        return _clf


def set_classifier(clf: IntentClassifier | None) -> None:
    """Tests / benchmarks: inject or reset."""
    global _clf
    _clf = clf
