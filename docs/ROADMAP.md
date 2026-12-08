# Roadmap

## Before a pilot (weeks 7–8)
0. If explanations are too slow on CPU, run Ollama on a machine with a GPU (set `OLLAMA_BASE_URL`), or evaluate a second
   model for resilience. The provider abstraction supports adding one without touching the rest of the code.
1. **Validate definitions** in `DATA_AND_METRICS.md` with Sales Ops, Finance and Billing. Update the catalog workbook status column.
2. **Connect real sources**: replace handler SQL with Flight Deck APIs / views. Keep the result contract.
3. **Real identity**: replace demo roles with SSO/JWT claims mapped to domain and BU/geography scopes.
4. **Run the benchmark with Ollama** on the target hardware (fills the `llm`/`hybrid` columns). Pick the CPU vs GPU host.
5. **Persist conversation state** in Postgres or Redis so the API can scale horizontally.
6. Try a neural embedding model (`EMBEDDING_PROVIDER=ollama`, e.g. nomic-embed-text) against the local LSA embeddings on the
   hold-out set. Move vector search into **pgvector** once the catalog grows beyond a few thousand phrasings.

## Pilot (1–2 months)
- Collect real executive questions from `query_log`. Add every 👎, clarification and refusal to the eval set every week.
- Track: share answered without AI, clarification rate, 👍/👎, P95 latency, model failure rate.
- Scheduled "morning brief": the same insights engine, pushed by email or Teams at 8 am.

## Extending to other Flight Deck domains
| Domain | Example approved questions |
|---|---|
| Delivery | Projects at risk of missing milestones; utilisation by practice; red/amber projects |
| Finance | Margin by BU (needs approved cost allocation); DSO trend; cash collections vs plan |
| HR | Headcount vs plan; attrition by BU; bench strength (needs stricter access rules) |

Each domain = YAML concepts + questions + handlers + domain scope. Router, LLM layer and UI need no change.

## Reuse across 1Inspira applications
- Package `classifier/`, `llm/`, `interpret.py` and `service.py` as an internal library (`inspira-query-layer`) with the
  catalog and handlers supplied by each application.
- One shared Ollama service (Llama 3) with per-application usage metering from `query_log`.
- Shared UI components (answer card, explanation panel, follow-up chips) as a React package.
