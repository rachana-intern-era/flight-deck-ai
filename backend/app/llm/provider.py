"""LLM access: Llama 3 8B served by Ollama.

The model is used only when the local Python classifier is unsure (routing) and for written
explanations. If it errors, times out, or returns unusable output (e.g. bad JSON), the caller falls
back to a deterministic path (clarification buttons / facts-only summary). A circuit breaker pauses
the model after repeated failures so a slow or stopped Ollama doesn't delay every question.

The `Provider` protocol keeps model integration provider-agnostic: another backend (a hosted API,
vLLM, etc.) can be added by implementing `chat()` and `health()`.
"""
import json
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Protocol

import httpx

from .. import config

log = logging.getLogger("flightdeck.llm")


class LLMUnavailable(Exception):
    def __init__(self, msg, attempts):
        super().__init__(msg)
        self.attempts = attempts


@dataclass
class LLMResult:
    text: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: float = 0.0
    attempts: list = field(default_factory=list)

    @property
    def cost_usd(self) -> float:
        return (self.prompt_tokens * config.COST_PER_1M_INPUT_TOKENS_USD +
                self.completion_tokens * config.COST_PER_1M_OUTPUT_TOKENS_USD) / 1e6


class Provider(Protocol):
    name: str

    def chat(self, messages: list[dict], json_mode: bool, timeout: float, max_tokens: int) -> LLMResult: ...
    def health(self) -> dict: ...


class OllamaProvider:
    def __init__(self, model: str, base_url: str, transport: httpx.BaseTransport | None = None):
        self.name = model
        self.model = model
        self.base_url = base_url.rstrip("/")
        self._client = httpx.Client(base_url=self.base_url, transport=transport, timeout=config.LLM_TIMEOUT_S)

    def chat(self, messages, json_mode=False, timeout=30.0, max_tokens=600) -> LLMResult:
        body = {"model": self.model, "messages": messages, "stream": False,
                "options": {"temperature": 0, "num_predict": max_tokens, "num_ctx": config.LLM_NUM_CTX}}
        if json_mode:
            body["format"] = "json"
        if config.OLLAMA_KEEP_ALIVE:
            body["keep_alive"] = config.OLLAMA_KEEP_ALIVE
        t0 = time.perf_counter()
        r = self._client.post("/api/chat", json=body, timeout=timeout)
        r.raise_for_status()
        data = r.json()
        text = (data.get("message") or {}).get("content", "")
        if not text.strip():
            raise ValueError("empty response")
        return LLMResult(text=text, model=self.model, prompt_tokens=int(data.get("prompt_eval_count", 0) or 0),
                         completion_tokens=int(data.get("eval_count", 0) or 0),
                         latency_ms=(time.perf_counter() - t0) * 1000)

    def health(self) -> dict:
        try:
            r = self._client.get("/api/tags", timeout=3)
            r.raise_for_status()
            names = [m.get("name", "") for m in r.json().get("models", [])]
            present = self.model in names or (":" not in self.model and
                                              any(n.split(":")[0] == self.model for n in names))
            return {"model": self.model, "host": self.base_url, "reachable": True, "model_pulled": present}
        except Exception as exc:
            return {"model": self.model, "host": self.base_url, "reachable": False, "error": str(exc)[:120]}


class LLM:
    """One model behind a circuit breaker: after LLM_FAILURE_THRESHOLD consecutive failures the model
    is skipped for LLM_COOLDOWN_S seconds and callers use their deterministic fallback straight away."""

    def __init__(self, provider: Provider):
        self.provider = provider
        self.failures = 0
        self.paused_until = 0.0
        self._lock = threading.Lock()

    @property
    def paused(self) -> bool:
        return time.time() < self.paused_until

    def complete(self, messages: list[dict], json_mode=False, timeout=None, max_tokens=600,
                 validate: Callable[[str], object] | None = None) -> tuple[LLMResult, object]:
        """Returns (result, parsed). `validate` parses/checks the text and raises if unusable."""
        name = self.provider.name
        if not config.LLM_ENABLED:
            raise LLMUnavailable("LLM disabled by configuration", [])
        if self.paused:
            raise LLMUnavailable(f"{name} paused after repeated failures",
                                 [{"model": name, "ok": False, "ms": 0, "error": "paused after repeated failures"}])
        t0 = time.perf_counter()
        try:
            res = self.provider.chat(messages, json_mode=json_mode, timeout=timeout or config.LLM_TIMEOUT_S,
                                     max_tokens=max_tokens)
            parsed = validate(res.text) if validate else res.text
        except Exception as exc:
            with self._lock:
                self.failures += 1
                if self.failures >= config.LLM_FAILURE_THRESHOLD:
                    self.paused_until = time.time() + config.LLM_COOLDOWN_S
            ms = round((time.perf_counter() - t0) * 1000)
            log.warning("LLM %s failed after %d ms: %s", name, ms, exc)
            raise LLMUnavailable(f"{name} failed", [{"model": name, "ok": False, "ms": ms,
                                                     "error": f"{type(exc).__name__}: {str(exc)[:120]}"}])
        with self._lock:
            self.failures = 0
            self.paused_until = 0.0
        res.attempts = [{"model": name, "ok": True, "ms": round(res.latency_ms)}]
        return res, parsed

    def status(self) -> dict:
        h = self.provider.health()
        h.update({"role": "Ollama model", "circuit_open": self.paused, "recent_failures": self.failures})
        return h


def parse_json(text: str) -> dict:
    t = text.strip()
    if t.startswith("```"):
        t = t.strip("`")
        t = t[t.find("{"):]
    s, e = t.find("{"), t.rfind("}")
    if s < 0 or e < 0:
        raise ValueError("no JSON object in response")
    return json.loads(t[s:e + 1])


_llm: LLM | None = None


def get_llm() -> LLM:
    global _llm
    if _llm is None:
        _llm = LLM(OllamaProvider(config.OLLAMA_MODEL, config.OLLAMA_BASE_URL))
    return _llm


def set_llm(llm: LLM) -> None:
    """Used by tests / benchmarks to inject a mock."""
    global _llm
    _llm = llm


def llm_status() -> list[dict]:
    return [get_llm().status()]
