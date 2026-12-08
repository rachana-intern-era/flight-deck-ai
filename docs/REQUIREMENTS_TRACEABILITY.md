# Requirements Traceability

Each requirement from the assignment brief, and where it is implemented or evidenced.

| § | Requirement | Status | Where |
|---|---|---|---|
| 2 | Understand natural-language questions | Done | `classifier/` (rules, entities, embeddings) + Llama 3 when unsure |
| 2 | Match to predefined, validated queries | Done | `catalog/catalog.yaml` → `queries/registry.py` |
| 2 | Inexpensive classification before expensive models | Done | Local Python classifier (rules + TF-IDF + embeddings, no AI cost) handles ~95 %; Llama 3 8B only when it is unsure and for explanations. Design choice: one local model instead of a separate small model |
| 2 | Deterministic SQL/API execution | Done | `queries/handlers.py` (18 parameterised handlers) |
| 2 | Follow-ups and drilldowns | Done | `router.resolve_followup`, follow-up chips, `drilldown_dims` |
| 2 | Escalate complex questions to a capable model | Done | `interpret.py` (REV-006, "why" follow-ups, "Explain this") |
| 2 | Minimise inference cost | Done | 94.6 % of eval questions need no LLM call (`eval/benchmark_report.md`) |
| 2 | Reusable architecture | Done | Config-driven catalog; `POST /api/classify`; domain-agnostic router, LLM layer and UI |
| 3A | 15–20 questions with ID, intent, metric, dimensions, filters, source, format, drilldowns, permissions | Done | 18 questions in `catalog.yaml` and `docs/Flight_Deck_Business_Question_Catalog_IMPLEMENTED.xlsx` |
| 3B | Extract domain, intent, entities, time period, confidence, route | Done | `/api/classify` returns all of them |
| 3B | Compare rules+embeddings, model classification, hybrid | Done (LLM column needs Ollama) | `eval/run_benchmark.py` modes `rules_tfidf`, `rules_embeddings`, `three_voters` (production), `llm`, `hybrid` |
| 3B | Decide: deterministic / composition / AI interpretation / cannot answer | Done | Routes `answer`, `explain` (composes several approved breakdowns), `clarify`, `unsupported` |
| 3C | Configurable registry, parameterised queries, central metrics | Done | `catalog.yaml`, `handlers.py`, `base.py` |
| 3C | User-specific access restrictions | Done | `security.py` + SQL row filters in `base.where()`; tested in `test_golden.py` |
| 3C | Metric definitions, source, freshness in results | Done | `metric_definition`, `source`, `as_of` on every answer |
| 3C | No unrestricted AI-generated SQL | Done | LLM may only return a catalog ID; injection test in `test_core.py` |
| 3C | Reuse existing Flight Deck APIs | Not possible yet | No production access. Synthetic data per §9; handlers are the only swap point |
| 3D | Explain trends, compare, summarise exceptions, suggest causes, recommend actions | Done | `interpret.py` (summary, facts, possible reasons, next steps, data needed) |
| 3D | Separate facts from hypotheses; no invented data | Done | Separate sections in the UI; number guard removes unsupported figures |
| 3E | Natural-language input, suggested questions | Done (by design, no pre-listed questions) | Chatbot: typed or spoken questions only; suggestions appear only as "Did you mean …?" options generated from the user's own question |
| 3E | Text, tables, simple charts | Done | Answer card: headline, KPIs, chart, insights, table, CSV |
| 3E | Follow-ups with context | Done | Example conversation from the brief works as written |
| 3E | Drilldowns to existing dashboards | Configurable | `DASHBOARD_BASE_URL` + per-question `dashboard:` paths (needs real Flight Deck URLs) |
| 3E | Clear "cannot answer reliably" | Done | Clarify / unsupported / denied cards with safe alternatives; "Did you mean …?" confirmation when the match is below 90 % confidence |
| 3E | Embedded within Flight Deck | Ready to embed | Standalone React app; can be iframed or mounted in Flight Deck |
| 4 | Layers 0–4 | Done | See `ARCHITECTURE.md` |
| 4 | Provider-agnostic model integration | Done | `llm/provider.py` (Provider protocol; Ollama/Llama 3 implementation) |
| 4 | Embeddings with PostgreSQL/pgvector where appropriate | Done | LSA embeddings stored in `catalog_embeddings`; pgvector deferred until the catalog is large (justified in `ARCHITECTURE.md`) |
| 5 | Questions per layer, confidence, model calls, tokens, cost per question / per 1,000, latency, failures | Done | `query_log`, `/api/metrics`, Usage & health page |
| 5 | Show when an LLM call is avoided and when escalation is justified | Done | Layer breakdown in the UI and benchmark report |
| 6 | ≥ 100 eval questions incl. paraphrases, follow-ups, ambiguous, unsupported | Done | `eval/eval_set.csv` (148) + `eval/eval_holdout.csv` (45) |
| 6 | Intent routing ≥ 95 % | Done | 99.2 % (eval), 97.5 % (hold-out) with rules + embeddings |
| 6 | Numeric correctness 100 % | Done | `tests/test_golden.py`: 19/19 match independent reference SQL |
| 6 | No fabricated numbers on unsupported questions | Done | 0 of 14 (eval) and 0 of 3 (hold-out) |
| 6 | Median and P95 latency | Done | Benchmark report and Usage & health page |
| 6 | Cost comparison, escalation effectiveness | Partly | Columns exist; LLM figures need a run with Ollama (`--sample 40` on CPU) |
| 7 | Question catalog with sample outputs | Done | Workbook "Sample Output" column (`scripts/export_catalog_samples.py`) |
| 7 | Working prototype | Done | `backend/` + `frontend/` |
| 7 | Reusable classification service | Done | `POST /api/classify` + catalog YAML |
| 7 | Benchmark report | Done | `eval/benchmark_report.md` |
| 7 | Technical documentation | Done | `README.md`, `docs/` |
| 7 | Future roadmap | Done | `docs/ROADMAP.md` |
| 9 | Scope boundaries respected | Done | No general agent, no NL-to-SQL, no record updates, sample data only |
