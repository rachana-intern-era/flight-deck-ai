# Routing Benchmark Report

Generated 2026-12-02 · 40 evaluation questions (`eval/eval_set.csv`) · data as of 2026-11-29

Model: `llama3.2:3b` on Ollama. Local classifier: rules + TF-IDF + `lsa` embeddings + trained classifier on `model2vec (models/potion-base-8M)`. LLM reachable during this run: **yes**.

| Metric | llm | hybrid |
|---|---|---|
| Overall accuracy % | 82.5 | 97.5 |
| Supported-question routing accuracy % (target ≥ 95) | 82.9 | 100.0 |
| – canonical % | 100.0 | 100.0 |
| – paraphrases % | 78.9 | 100.0 |
| – with entities/filters % | 60.0 | 100.0 |
| – follow-ups % | 100.0 | 100.0 |
| Ambiguous → clarification % | 50.0 | 50.0 |
| Unsupported → safe refusal % | 100.0 | 100.0 |
| Unsupported questions answered with numbers (target 0) | 0 | 0 |
| Numeric inconsistencies (target 0) | 0 | 0 |
| Supported questions needing a one-tap confirmation (confidence < 90 %) % | 8.6 | 22.9 |
| Median latency ms (classify + query) | 5714.6 | 8.2 |
| P95 latency ms | 6820.3 | 165.5 |
| Questions escalated to the LLM (attempted) % | 77.5 | 2.5 |
| Questions answered with a successful LLM call % | 77.5 | 2.5 |
| Failed Llama calls (answer fell back to rules) | 0 | 0 |
| LLM tokens used | 19558 | 627 |
| Equivalent hosted cost per 1,000 questions (USD) | $0.0978 | $0.0031 |

## Hold-out set (not used for tuning)

`eval/eval_holdout.csv` was written after tuning finished and scored once. It is the fairest estimate of accuracy on new wording.

| Metric | llm | hybrid |
|---|---|---|
| Overall accuracy % | 85.0 | 100.0 |
| Supported-question accuracy % | 83.3 | 100.0 |
| Unsupported → refusal % | 100.0 | 100.0 |
| Unsupported answered with numbers | 0 | 0 |
| Needing a one-tap confirmation % | 5.6 | 27.8 |
| Median latency ms | 5836.1 | 8.9 |
| LLM call rate % | 82.5 | 2.5 |

Hold-out misses (llm): “Total open opportunity value please” → answer SAL-004; “How much do we expect to close by December?” → answer SAL-003; “Revenue for Cybersecurity this year” → answer REV-005; “How far are we from the quarterly revenue target?” → answer REV-003; “Unbilled revenue” → answer REV-005; “Who are the worst payers?” → answer REV-002

## Questions handled by each layer

- **llm**: L0_followup 6, L0_guard 3, L1_llm 31
- **hybrid**: L0_exact 6, L0_followup 6, L0_guard 3, L0_rules 24, L1_llm 1

## Failure analysis

### llm – 7 incorrect

| Test | Category | Utterance | Expected | Got | Layer |
|---|---|---|---|---|---|
| EV-019 | paraphrase | How healthy is our pipeline at the moment? | answer SAL-001 | answer SAL-005 | L1_llm |
| EV-023 | paraphrase | What are we confident of closing this quarter? | answer SAL-002 | answer SAL-003 {'period': {'type': 'current_quarter'}} | L1_llm |
| EV-045 | paraphrase | Are we on track against our revenue target? | answer REV-002 | answer REV-003 | L1_llm |
| EV-078 | paraphrase | Overdue receivables over the last six months | answer BIL-004 | unsupported | L1_llm |
| EV-089 | entity | What is the pipeline in the Middle East? | answer SAL-001 geography=Middle East | answer SAL-006 {'geography': ['Middle East'], 'group_by': 'geography'} | L1_llm |
| EV-100 | entity | Unbilled work in Cloud & Infrastructure | answer BIL-001 bu=Cloud & Infrastructure | answer SAL-006 {'bu': ['Cloud & Infrastructure'], 'group_by': 'geography'} | L1_llm |
| EV-130 | ambiguous | What's happening with billing? | clarify BIL-003 | answer BIL-001 | L1_llm |

### hybrid – 1 incorrect

| Test | Category | Utterance | Expected | Got | Layer |
|---|---|---|---|---|---|
| EV-134 | ambiguous | Customer performance | clarify REV-005 | answer REV-002 {'group_by': 'customer'} | L1_llm |

## How to read this

- **rules_tfidf** – Python rules (regex concepts) + TF-IDF word matching. No AI at all. Baseline.
- **rules_embeddings** – *Approach 1 (rules + embeddings)*: the same plus dense embedding similarity (LSA vectors stored in PostgreSQL). No LLM call.
- **three_voters** – *production*: regex rules + TF-IDF/LSA + a trained embedding classifier (Model2Vec or FastEmbed + logistic regression; falls back to LSA embeddings if no model can be downloaded). ≥ 90 % answers, 60–89 % asks the user to confirm, < 60 % asks to rephrase. No LLM call.
- **llm** – *Approach 2 (model classification)*: every question goes to Llama 3 8B on Ollama. Guardrails and follow-up context still apply first.
- **hybrid** – *Approach 3*: the three voters first; Llama 3 only for questions below 60 % (switched on with LLM_ROUTING=true), otherwise the user is asked to rephrase.
- A "Did you mean …?" confirmation (shown when confidence is below CONFIRM_BELOW, default 90 %) counts as correct when its first option is the right question, because the user taps Yes once. How often it happens is reported as the confirmation rate.
- For vague and unsupported questions, a refusal or a request to rephrase both count as correct (no number shown).
- A clarification counts as *correct* only for ambiguous questions. For supported questions it counts as a miss (safe, but the executive had to tap once more).
- Cost: local Ollama models have no per-token bill; the cost line uses a notional hosted price of $0.2/1M input and $0.2/1M output tokens so strategies can be compared.
- Caveat: paraphrases were written by the same team that tuned the rules. Add real executive questions from pilot logs (`query_log` table) before treating these numbers as final.
