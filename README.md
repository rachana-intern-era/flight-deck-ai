# Flight Deck – AI-Powered Intelligent Query & Decision Support Layer

Executives ask business questions in everyday words and get **accurate, traceable answers** from approved
queries, with charts, plain-English insights and, only when needed, an AI explanation.

> Deterministic systems provide the numbers. AI only helps understand the question and explain the result.

| | |
|---|---|
| **Frontend** | React 18 + Vite, plain CSS, Recharts |
| **Backend** | Python 3.11+, FastAPI, Uvicorn, REST |
| **Database** | PostgreSQL (16+; tested on 16, compatible with 19), SQLAlchemy 2, Psycopg 3, optional Neon backup |
| **AI** | Llama 3 on Ollama – writes "Why?" explanations (routing only if `LLM_ROUTING=true`) |
| **Embeddings** | Local LSA vectors (numpy, no download) stored in PostgreSQL; optional Ollama embedding model |
| **Classifier** | Three voters, no AI call: regex rules + TF-IDF/LSA + trained embedding classifier (Model2Vec or FastEmbed + logistic regression). ≥ 90 % answer · 60–89 % confirm · < 60 % rephrase |

## Results at a glance

Measured on a CPU-only Windows laptop with Model2Vec (`eval/benchmark_report.md`, `eval/dummy_report.md`).

| | Result | Target |
|---|---|---|
| Routing accuracy, 148-question eval set / 45-question hold-out set | **100 % / 100 %** | ≥ 95 % |
| Dummy executive questions: blind set **before tuning** (40) | **90 %** | ≥ 95 % |
| Dummy executive questions after fixing the gaps found: tuning set (75) / blind set (40) | **100 % / 100 %** | ≥ 95 % |
| Numeric correctness vs independent reference SQL (18 questions + row-level security) | **100 %** (19/19) | 100 % |
| Unsupported / unsafe questions answered with numbers | **0** | 0 |
| Questions routed with **no LLM call** | **100 %** | – |
| Questions needing a one-tap "Did you mean …?" confirmation | **3–12 %** | – |
| Median / P95 latency, classify + SQL | **~8 ms / ~41 ms** | – |
| Llama-only routing (`llama3.2:3b`, 40-question sample) for comparison | 82.5 %, ~5.7 s per question | – |

The blind-set figure of 90 % is the honest estimate for unseen wording: the other sets were used to tune the
classifier. Real executive questions are the next test.

## Quick start

### 1. PostgreSQL
```bash
createdb flightdeck            # or use any Postgres 15+ / Neon database
```

### 2. Ollama
```bash
# install from https://ollama.com, then:
ollama pull llama3.2:3b         # or llama3:8b on a machine with a GPU
```

### 3. Backend
```bash
cd backend
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env            # set your DATABASE_URL password and OLLAMA_MODEL
# one-time download of the embedding model (~30 MB); then set ML_MODEL_PATH=models/potion-base-8M in .env
python -c "from huggingface_hub import snapshot_download; snapshot_download('minishlab/potion-base-8M', local_dir='models/potion-base-8M')"
python -m app.seed --as-of 2026-11-29                  # creates tables + realistic sample data
uvicorn app.main:app --reload --port 8000
pytest -q                       # 62 tests incl. 19 numeric-correctness checks (needs the seeded database)
```

### 4. Frontend
```bash
cd frontend
npm install
npm run dev                     # http://localhost:5173  (proxies /api to :8000)
```

### 5. Benchmark
```bash
cd backend
python ../eval/run_benchmark.py --modes three_voters   # production classifier → eval/benchmark_report.md
python ../eval/run_benchmark.py --modes llm,hybrid --sample 40   # Llama routing for comparison (slow on CPU)
python ../eval/run_dummy.py                  # dummy executive question sets → eval/dummy_report.md
python ../scripts/export_catalog_samples.py  # refresh "Sample Output" column in the catalog workbook
```

**No Ollama yet?** Everything still works. Answers come from approved queries, and explanations fall back to measured
facts. To demo the AI panel without the real model, run the **test double**
`uvicorn tests.mock_ollama:app --port 11434` from `backend/`. It is not a language model.

## Try this conversation
1. *What is our pending billing this quarter?* → approved query, no AI
2. *Which BU accounts for the highest amount?* → follow-up keeps the pending-billing context
3. *Why is it so high?* → AI explanation grounded in extra breakdowns (by customer, by reason, by practice)
4. Switch the role to **Vikram Rao – Head, Data & AI** → the same questions now show only Data & AI rows
5. *Delete the Zenith Steel invoices* → polite refusal with safe alternatives

## Repository layout
```
backend/
  app/catalog/catalog.yaml     ← the question catalog: definitions, paraphrases, classifier signals, drilldowns
  app/queries/handlers.py      ← 18 approved, parameterised SQL handlers + deterministic insights
  app/queries/registry.py      ← access checks, metadata (definition, source, freshness), parameter whitelisting
  app/classifier/              ← text normalisation, entity extraction, rules+TF-IDF, embeddings, hybrid router
  app/llm/provider.py          ← Ollama provider (Llama 3), circuit breaker, token/cost accounting
  app/interpret.py             ← evidence-grounded explanations + invented-number guard + rule-based fallback
  app/service.py               ← orchestration + telemetry (query_log table)
  app/main.py                  ← FastAPI endpoints
  app/seed.py                  ← synthetic data generator (Indian FY, INR)
  tests/                       ← pytest suite + mock Ollama test double
frontend/src/                  ← React UI (Ask view + Usage & health view)
eval/                          ← eval_set.csv (148), eval_holdout.csv (45), run_benchmark.py, benchmark_report.md
docs/                          ← architecture, data & metric definitions, API, roadmap, implemented catalog workbook
scripts/                       ← start_dev.sh, backup_to_neon.sh
```

## Documentation
- [Architecture & design decisions](docs/ARCHITECTURE.md): layers, model choice, security, cost
- [Data model & metric definitions](docs/DATA_AND_METRICS.md): assumptions that need business sign-off
- [API & configuration](docs/API_AND_CONFIG.md): endpoints, environment variables, adding a question
- [Roadmap](docs/ROADMAP.md): extending to other Flight Deck domains and 1Inspira applications
- [Implemented catalog workbook](docs/Flight_Deck_Business_Question_Catalog_IMPLEMENTED.xlsx), with mappings and sample outputs
- [Requirements traceability](docs/REQUIREMENTS_TRACEABILITY.md): every assignment requirement → where it is implemented