# Architecture & Design Decisions

## 1. Request flow

```
Executive (types, speaks, or taps a question)
        │
        ▼
┌──────────────────────────────────────────────────────────────────────────┐
│ Layer 0 – Python classifier (no AI, ~1–3 ms)                              │
│  0a Guardrails: write actions, SQL, restricted data, out-of-scope → refuse │
│  0b Follow-ups: "why?", "by customer", "what about India?" → reuse context │
│  0c Exact match against canonical questions & paraphrases                  │
│  0d Concept rules (regex) + TF-IDF + embedding similarity → confidence     │
│      Entities: BU, geography, practice, customer, stage, period, top-N,    │
│      days, breakdown dimension                                             │
└──────────────────────────────────────────────────────────────────────────┘
        │ confident? ──yes──────────────────────────────┐
        │ no                                            │
        ▼                                               │
┌───────────────────────────────────────────┐           │
│ Layer 1 – Llama 3 8B (only if unsure)      │           │
│  via Ollama, prompt lists catalog IDs      │           │
│  Output: approved question ID or NONE      │           │
│  (validated against the catalog; no SQL)   │           │
│  Both fail / unsure → clarification buttons│           │
└───────────────────────────────────────────┘           │
        │                                               │
        ▼                                               ▼
┌──────────────────────────────────────────────────────────────────────────┐
│ Layer 2 – Deterministic execution                                          │
│  Query registry → approved, parameterised SQL handler                      │
│  Role check (domain) + row-level filters (BU / geography) in SQL           │
│  Returns numbers + metric definition + source + as-of date                 │
│  + rule-based insights ("what stands out")                                 │
└──────────────────────────────────────────────────────────────────────────┘
        │ explanation needed? ("why", REV-006, "Explain this" button)
        ▼
┌──────────────────────────────────────────────────────────────────────────┐
│ Layer 3 – AI interpretation (selective)                                    │
│  Evidence = result + extra approved breakdowns                             │
│  Llama 3 8B (Ollama) ──fail/timeout──► rule-based facts-only summary       │
│  Output split into: facts · possible reasons (hypotheses) · next steps     │
│  Number guard removes any statement quoting a figure not in the evidence   │
└──────────────────────────────────────────────────────────────────────────┘
        │
        ▼
Layer 4 – React UI: headline, KPIs, chart, insights, AI panel, table/CSV, follow-up chips, dashboard link, trust line
Telemetry for every question → query_log (layer, confidence, model, tokens, cost, latency, feedback)
```

## 2. Why this design

| Decision | Reason |
|---|---|
| **Python classifier first** | Catalog questions are a closed set of 18 intents. Regex concepts + TF-IDF reach 95–99 % accuracy in ~3 ms, at zero cost and fully explainably. An LLM adds 1–5 s on CPU for no accuracy gain on these. |
| **Embeddings (LSA) in Layer 0** | Dense vectors from the catalog's own questions (TF-IDF → SVD, numpy). They catch typos and related wording that exact words miss: hold-out accuracy rose from 95.0 % to 97.5 % at no extra latency. No model download, so it works on restricted networks. Vectors are stored in PostgreSQL (`catalog_embeddings`). With ~140 vectors, in-memory search is faster than pgvector; switch to pgvector when the catalog reaches thousands of entries. On their own, LSA embeddings misfire on vague questions, so they act as one signal in the score, never as a standalone decision. |
| **Reusable classification service** | `POST /api/classify` returns domain, intent, entities, confidence and route without executing anything, so other 1Inspira applications can reuse the router with their own catalog YAML. |
| **One model, used sparingly** | Llama 3 8B on Ollama is the only language model. The local Python classifier (rules + TF-IDF + embeddings) is the inexpensive first layer and answers ~95 % of questions with no model call, so a second, smaller model isn't needed. One model is also simpler to install, run and maintain on a laptop. |
| **Three-voter classifier, no LLM in routing** | Regex concept rules + TF-IDF/LSA + a trained embedding classifier (Model2Vec `potion-base-8M` or FastEmbed `bge-small`, with logistic regression trained on the catalog's ~140 phrasings) vote with weights 0.70 / 0.15 / 0.15. Bands: **≥ 90 %** answer, **60–89 %** "Did you mean …?" with the top suggestions, **< 60 %** ask the user to rephrase. Llama 3 is kept for "Why?" explanations only (optional routing with `LLM_ROUTING=true`). If no embedding model can be downloaded, the classifier trains on the local LSA vectors instead, so the app still works. |
| **Chatbot, not a menu** | The executive asks in their own words; the app shows no suggested questions, tiles to tap or follow-up chips. The only buttons are the "Did you mean …?" options generated from the user's own question. |
| **User-side confirmation below 90 %** | When the matched question is less than 90 % certain (rules or Llama), the user sees "I'm about 82 % sure you mean … Is that right?" with the best match first as one tap, plus up to two alternatives. Exact matches, follow-ups and tapped questions are never re-asked. In the benchmark about 1 in 4 supported questions needs this tap, and the first option was right every time. Configurable with `CONFIRM_BELOW`. |
| **LLM only as a fallback router** | Handles unusual wording. It may only return an ID from the catalog, and the output is validated, so it cannot invent a query. |
| **No NL-to-SQL** | Required by scope. Numbers must be traceable to validated definitions. |
| **Llama 3 8B on Ollama** | Runs locally (GPU or CPU), so no business data leaves the network and there is no per-token bill. Good instruction-following and JSON output for its size. |
| **Circuit breaker** | Errors, timeouts *and* invalid output (bad JSON, unknown question ID, empty summary) count as failures. After two in a row the model is paused for 60 s, so a stopped or overloaded Ollama doesn't add a 3-minute wait to every question. |
| **Graceful degradation** | If Llama 3 is down or slow, numbers still come from approved queries, low-confidence questions get clarification buttons, and explanations become facts-only summaries. The UI says so plainly. |
| **Rule-based insights** | "What stands out" (largest contributor, concentration, run-rate vs target, aged items, biggest change) is computed in Python. Executives get insight on every answer without AI cost or hallucination risk. |
| **Evidence-grounded explanations** | The model sees only pre-formatted numbers, must separate facts from hypotheses, and every sentence is checked: any amount or percentage not present in the evidence is removed and the removal is shown to the user. |
| **Config-driven catalog** | `catalog.yaml` holds definitions, paraphrases, classifier signals, drilldowns, follow-ups and dashboard links. A new question that reuses an existing handler needs no code change. |

## 3. Designing for senior executives

- **No prompting skills needed.** Tap-to-ask KPI tiles and question cards, rotating example placeholders, voice input
  (browser speech recognition, `en-IN`), and one-tap follow-up chips ("By customer", "Why is it so high?").
- **Never a dead end.** Vague questions ("How are we doing?") get big option buttons, not an error. Refusals always
  suggest questions that *can* be answered.
- **Readable.** 19 px base font with a three-step text-size switch, serif headline numbers, Indian units (₹ Cr / L),
  high-contrast colours, 48 px+ touch targets, visible focus rings, read-aloud button, printable layout.
- **Trust signals on every answer.** "✔ Approved data", source system, as-of date, response time, whether AI was used
  (or that it was unavailable), plus "How is this calculated?" with the metric definition.
- **Facts vs opinions.** AI reasons appear in a dashed amber box headed "Possible reasons – to be confirmed".

## 4. Security
- Access is enforced **server-side**: domain check before execution, plus BU / geography row filters appended to every SQL
  statement (`queries/base.py::where`). The LLM never sees or decides permissions.
- All user values are **bind parameters**. Only whitelisted dimension names are interpolated. Tested with an injection string.
- Guardrails refuse write actions (update, delete, send, approve…), raw SQL, requests for restricted data, new metric
  creation, predictions and out-of-scope topics (HR, profit, etc.).
- Demo roles (`security.py`): CEO (all), CFO (Revenue + Billing), Head of Data & AI (all topics, one BU), US Sales Director
  (Sales only, US only). Replace with the Flight Deck identity provider in production.

## 5. Cost & observability
Every question is logged to `query_log` with: route and layer, matched question, confidence, LLM calls, models used,
failed model calls, prompt/completion tokens, notional cost, latency split (classify / query / LLM), errors and 👍/👎 feedback.
The **Usage & health** page shows the share answered without AI, P50/P95 latency, cost per 1,000 questions, model status
(reachable / downloaded / paused) and recent questions. Local models cost nothing per token, so cost uses a configurable
notional hosted price to compare strategies.

**When an LLM call is avoided:** canonical or paraphrased catalog questions, follow-ups, menu/button taps, guardrail refusals.
**When escalation is justified:** wording the rules can't place confidently (≈5 % in the benchmark), and "why" questions
where a written synthesis of several breakdowns adds value.

## 6. Reliability
- Primary DB unreachable at start-up → automatic switch to `BACKUP_DATABASE_URL` (Neon). `scripts/backup_to_neon.sh` copies data.
- Model circuit breaker as above; every failed model call is recorded in telemetry and shown on the health page.
- Executives never see stack traces. Errors produce a friendly message plus suggested questions.

## 7. Known limitations
- The number guard checks that figures *exist* in the evidence, not that they're attributed to the right entity.
  Attribution errors are still possible in AI text, which is why reasons are labelled as hypotheses.
- Conversation context is in memory (per server process). Use Redis or Postgres for multi-instance deployment.
- Paraphrases in `eval_set.csv` were written by the builder. Grow the evaluation set from real pilot questions (`query_log`).
- All data is synthetic. Every metric definition is an assumption until signed off (see `DATA_AND_METRICS.md`).
