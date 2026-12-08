# API, Configuration & Extension Guide

## Endpoints (FastAPI; interactive docs at `http://localhost:8000/docs`)
| Method | Path | Purpose |
|---|---|---|
| POST | `/api/ask` | Ask a question. Body: `{text, session_id, user_id, action?}` |
| POST | `/api/classify` | **Classification only** (reusable service). Body: `{text, use_llm?, context_question_id?, context_params?}` → `{route, layer, question_id, domain, intent, params, confidence, options, llm_model}` |
| GET | `/api/catalog?user_id=` | Suggested questions grouped by domain (with access flags) |
| GET | `/api/kpis?user_id=` | Home tiles: pipeline, revenue vs target, pending billing, overdue |
| GET | `/api/users` | Demo roles |
| POST | `/api/feedback` | `{log_id, value: 1 or -1}` |
| POST | `/api/session/reset` | Clear conversation context |
| GET | `/api/metrics` | Observability: layers, AI share, tokens, cost, latency, recent questions, model status |
| GET | `/api/health` | DB status (primary / Neon backup) and status of both LLMs |

`action` lets the UI skip classification entirely (zero cost):
- `{"question_id": "BIL-001", "params": {...}}`: a tapped suggested question
- `{"follow_up": true, "group_by": "customer"}`, `{"follow_up": true, "question_id": "REV-003"}`, `{"follow_up": true, "explain": true}`: follow-up chips

### Response (kind = `answer`)
```jsonc
{
  "kind": "answer", "question_id": "BIL-001", "domain": "Billing", "intent": "Lookup", "title": "Pending billing",
  "headline": "₹19.2 Cr of delivered work is waiting to be billed (44 items). ...",
  "kpis": [{"label": "Pending billing", "value": 191900000.0, "fmt": "inr"}],
  "chart": {"type": "bar", "x": "label", "series": [...], "data": [...]},
  "table": {"columns": [...], "rows": [...]},
  "insights": [{"text": "...", "tone": "bad|warn|good|info"}],
  "explanation": {"summary": "...", "facts": [], "possible_reasons": [], "next_steps": [], "data_needed": [],
                  "generated_by": "ai|rules", "model": "llama3:8b", "removed_statements": 0},
  "metric_definition": "...", "source": {"name": "...", "as_of": "2026-11-29", "query_id": "pending_billing", "approved": true},
  "scope_note": null, "filters_applied": [], "params": {"group_by": "bu"}, "follow_ups": [...], "dashboard_url": "...",
  "route": "answer", "layer": "L0_rules", "confidence": 0.82, "answered_without_ai": true,
  "timing": {"total_ms": 12.1, "classify_ms": 3.2, "query_ms": 7.4, "llm_ms": 0},
  "llm": {"calls": 0, "models": [], "failures": 0, "prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0},
  "log_id": 42, "session_id": "..."
}
```
Other kinds: `explanation`, `clarify` (with `options`), `unsupported`, `denied`, `error` (with `suggestions`).

## Configuration (`backend/.env`, see `.env.example`)
| Variable | Default | Meaning |
|---|---|---|
| DATABASE_URL | local postgres | Primary database |
| BACKUP_DATABASE_URL | – | Neon URL used automatically if the primary is down at start-up |
| OLLAMA_BASE_URL | http://localhost:11434 | Ollama host |
| OLLAMA_MODEL | llama3:8b | The language model (routing when unsure + explanations) |
| EMBEDDING_PROVIDER / EMBEDDING_MODEL | lsa / nomic-embed-text | `lsa` = local, no download; `ollama` = Ollama embedding model |
| OLLAMA_KEEP_ALIVE | 30m | Keeps models loaded between questions |
| INTERPRET_MAX_TOKENS | 350 | Length cap for explanations (shorter = faster on CPU) |
| LLM_TIMEOUT_S / LLM_CLASSIFY_TIMEOUT_S | 180 / 60 | Per-attempt timeouts (sized for CPU-only laptops) |
| LLM_FAILURE_THRESHOLD / LLM_COOLDOWN_S | 2 / 60 | Circuit breaker: pause the model after repeated failures |
| LLM_ENABLED | true | Turn all AI off (numbers still work) |
| CONFIDENCE_DIRECT / CONFIDENCE_MIN / AMBIGUITY_MARGIN | 0.60 / 0.30 / 0.08 | Routing thresholds |
| ML_ENABLED / ML_ENCODER | true / model2vec | Trained intent classifier (third voter); encoder order model2vec → fastembed → local LSA |
| MODEL2VEC_MODEL / FASTEMBED_MODEL / ML_MODEL_PATH | potion-base-8M / bge-small-en-v1.5 / (empty) | Models to download from Hugging Face, or a local folder when downloads are blocked |
| LLM_ROUTING | false | Let Llama 3 try questions scoring below 0.60 before asking the user to rephrase |
| CONFIRM_BELOW | 0.90 | Below this confidence the user confirms the matched question ("Did you mean …?") before any number is shown; 0 turns it off |
| COST_PER_1M_*_TOKENS_USD | 0.20 | Notional cost for reporting |
| DASHBOARD_BASE_URL | (empty) | Existing Flight Deck dashboards; empty hides the "Open dashboard" button |

## Adding a question
1. **Reusing a handler** (e.g. "Revenue by practice this year"): add an entry to `app/catalog/catalog.yaml` with `id`,
   `domain`, `intent`, `handler`, `metric`, `source`, `default_group_by`, paraphrases and `signals`. No code change.
2. **New metric**: write a handler in `app/queries/handlers.py` (use `where()` so access rules apply, and return
   headline / kpis / chart / table / insights / evidence), register it in `HANDLERS`, then add the YAML entry.
3. Add paraphrases to `eval/eval_set.csv`, run `python ../eval/run_benchmark.py`, and check accuracy stays ≥ 95 %.

## Adding a domain (e.g. Delivery, HR) or another 1Inspira application
Add concepts and questions to the YAML (or a second YAML per application), add handlers for the new source, and extend
`UserScope.domains`. The router, LLM layer, interpretation guard, telemetry and UI are domain-agnostic.

## Pointing at real Flight Deck data
Replace the SQL inside each handler, or call existing Flight Deck APIs from the handler. Keep the return contract the
same. `FACTS`, `DIMS` and `where()` in `queries/base.py` are where table and column names live.
