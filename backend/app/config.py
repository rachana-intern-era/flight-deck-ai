"""Central configuration. Every value can be overridden with an environment variable
(or a .env file in the backend folder)."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def _load_dotenv() -> None:
    env = BASE_DIR.parent / ".env"
    if not env.exists():
        return
    for line in env.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv()


def _f(name: str, default: float) -> float:
    return float(os.getenv(name, default))


# --- Database -------------------------------------------------------------
DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql+psycopg://postgres:postgres@localhost:5432/flightdeck"
)
# Optional Neon (cloud) database used automatically if the primary is unreachable.
BACKUP_DATABASE_URL = os.getenv("BACKUP_DATABASE_URL", "")

# --- LLM layer: Llama 3 8B on Ollama ---------------------------------------
# Used only when the local classifier is unsure (routing) and for written explanations.
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", os.getenv("PRIMARY_MODEL", "llama3:8b"))
# Timeouts are generous because a laptop CPU needs 30-120 s for an 8B-model explanation.
LLM_TIMEOUT_S = _f("LLM_TIMEOUT_S", 180)
LLM_CLASSIFY_TIMEOUT_S = _f("LLM_CLASSIFY_TIMEOUT_S", 60)
OLLAMA_KEEP_ALIVE = os.getenv("OLLAMA_KEEP_ALIVE", "30m")  # keep models loaded between questions
INTERPRET_MAX_TOKENS = int(os.getenv("INTERPRET_MAX_TOKENS", 220))
EVIDENCE_MAX_CHARS = int(os.getenv("EVIDENCE_MAX_CHARS", 1400))   # less evidence text = faster on CPU
LLM_NUM_CTX = int(os.getenv("LLM_NUM_CTX", 2048))
EXPLANATION_CACHE_SIZE = int(os.getenv("EXPLANATION_CACHE_SIZE", 200))  # repeat "why?" questions answer instantly
# Circuit breaker: after N consecutive failures a model is skipped for COOLDOWN seconds
LLM_FAILURE_THRESHOLD = int(os.getenv("LLM_FAILURE_THRESHOLD", 2))
LLM_COOLDOWN_S = _f("LLM_COOLDOWN_S", 60)
LLM_ENABLED = os.getenv("LLM_ENABLED", "true").lower() == "true"

# Local models have no per-token bill. To make cost comparable with hosted
# options we record a notional "equivalent hosted cost" (USD per 1M tokens).
COST_PER_1M_INPUT_TOKENS_USD = _f("COST_PER_1M_INPUT_TOKENS_USD", 0.20)
COST_PER_1M_OUTPUT_TOKENS_USD = _f("COST_PER_1M_OUTPUT_TOKENS_USD", 0.20)

# --- Embeddings (Layer 0 semantic matching) ----------------------------------
# "lsa" = local numpy embeddings, no download.  "ollama" = an Ollama embedding model.
EMBEDDING_PROVIDER = os.getenv("EMBEDDING_PROVIDER", "lsa").lower()
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "nomic-embed-text")
EMBED_ACCEPT = _f("EMBED_ACCEPT", 0.62)       # accept an embedding match on its own above this
EMBED_AGREE = _f("EMBED_AGREE", 0.45)         # ...or above this when it agrees with the rules' top pick
EMBED_MARGIN = _f("EMBED_MARGIN", 0.06)

# --- Trained intent classifier (third voter: embeddings + logistic regression) -----
ML_ENABLED = os.getenv("ML_ENABLED", "true").lower() == "true"
ML_ENCODER = os.getenv("ML_ENCODER", "model2vec").lower()      # model2vec | fastembed | lsa
MODEL2VEC_MODEL = os.getenv("MODEL2VEC_MODEL", "minishlab/potion-base-8M")
FASTEMBED_MODEL = os.getenv("FASTEMBED_MODEL", "BAAI/bge-small-en-v1.5")
ML_MODEL_PATH = os.getenv("ML_MODEL_PATH", "").strip()           # local model folder (offline copy)
ML_C = _f("ML_C", 10.0)                                          # logistic-regression strength

# --- Classifier thresholds (tuned on eval/eval_set.csv) --------------------
# Confidence bands for the local classifier (rules + TF-IDF/LSA + trained embedding classifier):
#   >= CONFIRM_BELOW (0.90)                 -> answer straight away
#   CONFIDENCE_DIRECT (0.60) .. 0.90        -> "Did you mean …?" with the top suggestions
#   <  CONFIDENCE_DIRECT                    -> unsupported / unclear: ask the user to rephrase
CONFIDENCE_DIRECT = _f("CONFIDENCE_DIRECT", 0.60)
CONFIDENCE_MIN = _f("CONFIDENCE_MIN", 0.30)         # alternatives shown in a confirmation must reach this
AMBIGUITY_MARGIN = _f("AMBIGUITY_MARGIN", 0.08)     # top-2 too close -> clarify
# Below this confidence the user confirms the matched question before any number is shown.
# Exact matches (1.0), follow-ups (0.9) and tapped questions are not asked again. 0 turns it off.
CONFIRM_BELOW = _f("CONFIRM_BELOW", 0.90)
# Llama 3 is used for "Why?" explanations. Set true to also let it try to route questions scoring below 0.60
# before the user is asked to rephrase.
LLM_ROUTING = os.getenv("LLM_ROUTING", "false").lower() == "true"

# --- Business calendar ------------------------------------------------------
FISCAL_YEAR_START_MONTH = 4  # April (Indian fiscal year)
CURRENCY = "INR"
# Base URL of the existing Flight Deck dashboards. Empty = hide the "Open dashboard" button.
DASHBOARD_BASE_URL = os.getenv("DASHBOARD_BASE_URL", "").strip()

CORS_ORIGINS = os.getenv("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",")
