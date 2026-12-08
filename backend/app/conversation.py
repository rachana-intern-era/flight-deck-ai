"""In-memory conversation state (per browser session). Swap for Redis/Postgres in production."""
import threading
import time

TTL_S = 4 * 3600
_lock = threading.Lock()
_sessions: dict[str, dict] = {}


def get(session_id: str) -> dict:
    with _lock:
        now = time.time()
        for k in [k for k, v in _sessions.items() if now - v["ts"] > TTL_S]:
            _sessions.pop(k, None)
        s = _sessions.setdefault(session_id, {"ts": now, "last": None, "turns": []})
        s["ts"] = now
        return s


def remember(session_id: str, question: str, result: dict | None) -> None:
    s = get(session_id)
    with _lock:
        if result and result.get("kind") in ("answer", "explanation") and result.get("question_id"):
            s["last"] = {"question_id": result["question_id"], "params": result.get("params", {}),
                         "headline": result.get("headline", ""), "user_id": result.get("user_id")}
        s["turns"] = (s["turns"] + [{"q": question, "kind": (result or {}).get("kind")}])[-20:]


def reset(session_id: str) -> None:
    with _lock:
        _sessions.pop(session_id, None)
