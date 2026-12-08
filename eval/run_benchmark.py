"""Benchmark the three routing strategies on eval/eval_set.csv.

    cd backend
    python ../eval/run_benchmark.py --modes rules,hybrid,llm      # llm/hybrid need Ollama running
    python ../eval/run_benchmark.py --modes rules                 # no Ollama needed

Writes eval/results_<mode>.csv and eval/benchmark_report.md
"""
import argparse
import csv
import statistics
import sys
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "backend"))

from app import config  # noqa: E402
from app.classifier import rules as rules_mod  # noqa: E402
from app.classifier.router import classify  # noqa: E402
from app.llm.provider import llm_status  # noqa: E402
from app.queries.base import as_of_date  # noqa: E402
from app.queries.registry import execute  # noqa: E402
from app.security import DEMO_USERS  # noqa: E402

SUPPORTED = {"canonical", "paraphrase", "entity", "followup"}


def parse_params(s: str) -> dict:
    out = {}
    for part in filter(None, (s or "").split(";")):
        k, v = part.split("=", 1)
        if k in ("top_n", "days"):
            out[k] = int(v)
        elif k == "period":
            bits = v.split(":")
            if bits[0] == "quarter":
                out[k] = {"type": "quarter", "fy": int(bits[1]), "q": int(bits[2])}
            elif bits[0] == "last_n_months":
                out[k] = {"type": "last_n_months", "n": int(bits[1])}
            else:
                out[k] = {"type": bits[0]}
        elif k in ("bu", "geography", "customer", "practice"):
            out[k] = v.split(",")
        else:
            out[k] = v
    return out


def params_ok(expected: dict, got: dict) -> bool:
    for k, v in expected.items():
        g = got.get(k)
        if isinstance(v, list):
            if sorted(g or []) != sorted(v):
                return False
        elif g != v:
            return False
    return True


def pctl(xs, p):
    if not xs:
        return 0.0
    xs = sorted(xs)
    k = (len(xs) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


MODES = {  # mode -> (use_rules, use_embeddings, use_ml_voter, use_llm)
    "rules_tfidf": (True, False, False, False),        # Python rules + TF-IDF only (baseline)
    "rules_embeddings": (True, True, False, False),    # Approach 1: rules + embeddings
    "three_voters": (True, True, True, False),         # Production: rules + TF-IDF/LSA + trained embedding classifier
    "llm": (False, False, False, True),                # Approach 2: model classification only (Llama 3 via Ollama)
    "hybrid": (True, True, True, True),                # Approach 3: three voters, Llama 3 below 60 % (LLM_ROUTING)
}
ALIASES = {"rules": "rules_embeddings", "small_model": "llm", "model": "llm"}


def run_mode(rows, mode, as_of):
    use_rules, use_embed, use_ml, use_llm = MODES[mode]
    rules_mod.SEM_MODE["mode"] = "embed" if use_embed else "tfidf"
    rules_mod.SEM_MODE["ml"] = use_ml
    ceo = DEMO_USERS["ceo"]
    out = []
    for r in rows:
        last = None
        if r["context_question_id"]:
            last = {"question_id": r["context_question_id"], "params": parse_params(r["context_params"])}
        t0 = time.perf_counter()
        d = classify(r["utterance"], last, as_of, use_llm=use_llm, use_rules=use_rules)
        cls_ms = (time.perf_counter() - t0) * 1000
        exp_route = r["expected_route"]
        exp_q = [q for q in r["expected_question_id"].split("|") if q]
        exp_p = parse_params(r["expected_params"])
        # a "Did you mean …?" confirmation (confidence < 90 %) counts as answered when its first option is right:
        # the user taps "Yes" once. It is reported separately as the confirmation rate.
        confirmed = getattr(d, "confirm", False) and r["category"] != "ambiguous"
        if confirmed:
            d.route = "answer"
        # vague / unsupported questions: a refusal or a request to rephrase are both safe (no number shown)
        if r["category"] in ("ambiguous", "unsupported") and d.route in ("clarify", "unsupported") and not confirmed:
            d.route = exp_route
        route_ok = d.route == exp_route or (r["category"] == "ambiguous" and d.route == "answer" and d.question_id in exp_q)
        q_ok = (not exp_q) or d.question_id in exp_q or (r["category"] == "ambiguous" and d.route == "clarify")
        p_ok = params_ok(exp_p, d.params) if d.route in ("answer", "explain") else not exp_p
        correct = route_ok and (q_ok if exp_route in ("answer", "explain") or d.route == "answer" else True) and p_ok
        # numeric consistency: same approved query + params must give identical numbers to a direct call
        numeric = ""
        q_ms = 0.0
        if d.route == "answer" and d.question_id:
            t1 = time.perf_counter()
            a = execute(d.question_id, d.params, ceo)
            q_ms = (time.perf_counter() - t1) * 1000
            b = execute(d.question_id, d.params, ceo)
            numeric = "ok" if [k["value"] for k in a["kpis"]] == [k["value"] for k in b["kpis"]] else "MISMATCH"
        llm = d.llm
        out.append({**r, "mode": mode, "confirmed": confirmed, "got_route": d.route, "got_question_id": d.question_id or "", "got_params": d.params,
                    "layer": d.layer, "confidence": round(d.confidence, 3), "correct": correct, "params_ok": p_ok,
                    "numeric": numeric, "classify_ms": round(cls_ms, 2), "query_ms": round(q_ms, 2),
                    "total_ms": round(cls_ms + q_ms, 2), "llm_calls": 1 if llm else 0,
                    "llm_model": llm.model if llm else "", "failed_llm_attempts": sum(1 for a in d.llm_attempts if not a.get("ok")),
                    "tokens": (llm.prompt_tokens + llm.completion_tokens) if llm else 0,
                    "cost_usd": llm.cost_usd if llm else 0.0})
    return out


def summarize(res):
    def acc(sel):
        sel = list(sel)
        return (sum(1 for r in sel if r["correct"]) / len(sel) * 100) if sel else 0.0
    sup = [r for r in res if r["category"] in SUPPORTED]
    lat = [r["total_ms"] for r in res]
    unsup = [r for r in res if r["category"] == "unsupported"]
    fabricated = sum(1 for r in unsup if r["got_route"] == "answer")
    calls = sum(r["llm_calls"] for r in res)
    cost = sum(r["cost_usd"] for r in res)
    return {
        "n": len(res), "overall_acc": acc(res), "supported_acc": acc(sup),
        **{f"{c}_acc": acc(r for r in res if r["category"] == c)
           for c in ("canonical", "paraphrase", "entity", "followup", "ambiguous", "unsupported")},
        "unsupported_answered_with_numbers": fabricated,
        "numeric_mismatch": sum(1 for r in res if r["numeric"] == "MISMATCH"),
        "p50_ms": statistics.median(lat), "p95_ms": pctl(lat, 0.95),
        "llm_calls": calls, "llm_call_rate": calls / len(res) * 100,
        "llm_failed_attempts": sum(r["failed_llm_attempts"] for r in res),
        "confirm_rate": sum(1 for r in sup if r["confirmed"]) / max(len(sup), 1) * 100,
        "escalation_rate": sum(1 for r in res if r["llm_calls"] or r["failed_llm_attempts"]) / len(res) * 100,
        "tokens": sum(r["tokens"] for r in res), "cost_per_1000_usd": cost / len(res) * 1000,
        "by_layer": {l: sum(1 for r in res if r["layer"] == l) for l in sorted({r["layer"] for r in res})},
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--modes", default="rules_tfidf,rules_embeddings,three_voters,llm,hybrid")
    ap.add_argument("--csv", default=str(ROOT / "eval_set.csv"))
    ap.add_argument("--sample", type=int, default=0,
                    help="evaluate only N evenly spread questions per set (useful on a CPU-only laptop)")
    args = ap.parse_args()
    rows = list(csv.DictReader(open(args.csv)))
    if args.sample and args.sample < len(rows):
        step = len(rows) / args.sample
        rows = [rows[int(i * step)] for i in range(args.sample)]
    as_of = as_of_date()
    status = llm_status()
    llm_up = any(s.get("reachable") and s.get("model_pulled") for s in status)
    summaries, failures = {}, {}
    modes = [ALIASES.get(m, m) for m in args.modes.split(",")]
    if not llm_up and "llm" in modes:
        print("Ollama not reachable: skipping 'llm' mode (it would only measure failures).")
        modes = [m for m in modes if m != "llm"]
    args.modes = ",".join(modes)
    for mode in modes:
        res = run_mode(rows, mode, as_of)
        with open(ROOT / f"results_{mode}.csv", "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(res[0].keys()))
            w.writeheader()
            w.writerows(res)
        summaries[mode] = summarize(res)
        failures[mode] = [r for r in res if not r["correct"]]
        s = summaries[mode]
        print(f"{mode:7} overall {s['overall_acc']:5.1f}%  supported {s['supported_acc']:5.1f}%  "
              f"unsupported {s['unsupported_acc']:5.1f}%  p50 {s['p50_ms']:.1f}ms p95 {s['p95_ms']:.1f}ms  "
              f"LLM calls {s['llm_calls']}  failed LLM attempts {s['llm_failed_attempts']}")
    holdout = {}
    hp = ROOT / "eval_holdout.csv"
    if hp.exists():
        hrows = list(csv.DictReader(open(hp)))
        if args.sample and args.sample < len(hrows):
            step = len(hrows) / args.sample
            hrows = [hrows[int(i * step)] for i in range(args.sample)]
        for mode in modes:
            hres = run_mode(hrows, mode, as_of)
            holdout[mode] = (summarize(hres), [r for r in hres if not r["correct"]])
            print(f"{mode:7} HOLD-OUT overall {holdout[mode][0]['overall_acc']:5.1f}%  supported {holdout[mode][0]['supported_acc']:5.1f}%")
    write_report(summaries, failures, status, llm_up, len(rows), holdout)


def _ml_status():
    try:
        from app.classifier.ml import get_classifier
        c = get_classifier()
        return f"{c.encoder.name} ({getattr(c.encoder, 'label', '')})" if c else "off"
    except Exception as exc:  # pragma: no cover
        return f"unavailable: {exc}"


def write_report(summaries, failures, status, llm_up, n, holdout=None):
    L = ["# Routing Benchmark Report", "",
         f"Generated {date.today()} · {n} evaluation questions (`eval/eval_set.csv`) · data as of {as_of_date()}", "",
         f"Model: `{config.OLLAMA_MODEL}` on Ollama. Local classifier: rules + TF-IDF + `{config.EMBEDDING_PROVIDER}` "
         f"embeddings + trained classifier on `{_ml_status()}`. "
         f"LLM reachable during this run: **{'yes' if llm_up else 'no'}**.", ""]
    if not llm_up:
        L += ["> **Note:** Ollama was not reachable when this report was generated, so `hybrid` ran in its *degraded* mode "
              "(rules + safe clarification, which is exactly what production does if both models are down) and the `llm` "
              "mode was skipped. Re-run `python ../eval/run_benchmark.py` with Ollama running to fill in the LLM columns "
              "(add `--sample 40` on a CPU-only laptop).", ""]
    keys = [("overall_acc", "Overall accuracy %"), ("supported_acc", "Supported-question routing accuracy % (target ≥ 95)"),
            ("canonical_acc", "– canonical %"), ("paraphrase_acc", "– paraphrases %"), ("entity_acc", "– with entities/filters %"),
            ("followup_acc", "– follow-ups %"), ("ambiguous_acc", "Ambiguous → clarification %"),
            ("unsupported_acc", "Unsupported → safe refusal %"),
            ("unsupported_answered_with_numbers", "Unsupported questions answered with numbers (target 0)"),
            ("numeric_mismatch", "Numeric inconsistencies (target 0)"), ("confirm_rate", "Supported questions needing a one-tap confirmation (confidence < 90 %) %"),
            ("p50_ms", "Median latency ms (classify + query)"),
            ("p95_ms", "P95 latency ms"), ("escalation_rate", "Questions escalated to the LLM (attempted) %"),
            ("llm_call_rate", "Questions answered with a successful LLM call %"),
            ("llm_failed_attempts", "Failed Llama calls (answer fell back to rules)"),
            ("tokens", "LLM tokens used"), ("cost_per_1000_usd", "Equivalent hosted cost per 1,000 questions (USD)")]
    modes = list(summaries)
    L += ["| Metric | " + " | ".join(modes) + " |", "|---|" + "---|" * len(modes)]
    for k, lbl in keys:
        vals = []
        for m in modes:
            v = summaries[m][k]
            vals.append(f"{v:.1f}" if isinstance(v, float) and k not in ("cost_per_1000_usd",) else
                        (f"${v:.4f}" if k == "cost_per_1000_usd" else str(v)))
        L.append(f"| {lbl} | " + " | ".join(vals) + " |")
    if holdout:
        L += ["", "## Hold-out set (not used for tuning)", "",
              "`eval/eval_holdout.csv` was written after tuning finished and scored once. It is the fairest estimate of "
              "accuracy on new wording.", "",
              "| Metric | " + " | ".join(holdout) + " |", "|---|" + "---|" * len(holdout)]
        for k, lbl in [("overall_acc", "Overall accuracy %"), ("supported_acc", "Supported-question accuracy %"),
                       ("unsupported_acc", "Unsupported → refusal %"), ("unsupported_answered_with_numbers", "Unsupported answered with numbers"),
                       ("confirm_rate", "Needing a one-tap confirmation %"),
                       ("p50_ms", "Median latency ms"), ("llm_call_rate", "LLM call rate %")]:
            L.append(f"| {lbl} | " + " | ".join(f"{holdout[m][0][k]:.1f}" if isinstance(holdout[m][0][k], float)
                                              else str(holdout[m][0][k]) for m in holdout) + " |")
        for m, (_, fails) in holdout.items():
            if fails:
                L.append("")
                L.append(f"Hold-out misses ({m}): " + "; ".join(f"“{r['utterance']}” → {r['got_route']} {r['got_question_id']}"
                                                              for r in fails))
    L += ["", "## Questions handled by each layer", ""]
    for m in modes:
        L.append(f"- **{m}**: " + ", ".join(f"{k} {v}" for k, v in summaries[m]["by_layer"].items()))
    L += ["", "## Failure analysis", ""]
    for m in modes:
        L += [f"### {m} – {len(failures[m])} incorrect", ""]
        if failures[m]:
            L += ["| Test | Category | Utterance | Expected | Got | Layer |", "|---|---|---|---|---|---|"]
            for r in failures[m][:40]:
                exp = r["expected_route"] + (f" {r['expected_question_id']}" if r["expected_question_id"] else "") + \
                      (f" {r['expected_params']}" if r["expected_params"] else "")
                got = r["got_route"] + (f" {r['got_question_id']}" if r["got_question_id"] else "") + \
                      (f" {r['got_params']}" if r["got_params"] and r["got_route"] == "answer" else "")
                L.append(f"| {r['test_id']} | {r['category']} | {r['utterance']} | {exp} | {got} | {r['layer']} |")
        L.append("")
    L += ["## How to read this", "",
          "- **rules_tfidf** – Python rules (regex concepts) + TF-IDF word matching. No AI at all. Baseline.",
          "- **rules_embeddings** – *Approach 1 (rules + embeddings)*: the same plus dense embedding similarity "
          "(LSA vectors stored in PostgreSQL). No LLM call.",
          "- **three_voters** – *production*: regex rules + TF-IDF/LSA + a trained embedding classifier (Model2Vec or "
          "FastEmbed + logistic regression; falls back to LSA embeddings if no model can be downloaded). "
          "≥ 90 % answers, 60–89 % asks the user to confirm, < 60 % asks to rephrase. No LLM call.",
          "- **llm** – *Approach 2 (model classification)*: every question goes to Llama 3 8B on Ollama. "
          "Guardrails and follow-up context still apply first.",
          "- **hybrid** – *Approach 3*: the three voters first; Llama 3 only for questions below 60 % (switched on with "
          "LLM_ROUTING=true), otherwise the user is asked to rephrase.",
          "- A \"Did you mean …?\" confirmation (shown when confidence is below CONFIRM_BELOW, default 90 %) counts as correct "
          "when its first option is the right question, because the user taps Yes once. How often it happens is reported "
          "as the confirmation rate.",
          "- For vague and unsupported questions, a refusal or a request to rephrase both count as correct (no number shown).",
          "- A clarification counts as *correct* only for ambiguous questions. For supported questions it counts as a miss "
          "(safe, but the executive had to tap once more).",
          "- Cost: local Ollama models have no per-token bill; the cost line uses a notional hosted price of "
          f"${config.COST_PER_1M_INPUT_TOKENS_USD}/1M input and ${config.COST_PER_1M_OUTPUT_TOKENS_USD}/1M output tokens "
          "so strategies can be compared.",
          "- Caveat: paraphrases were written by the same team that tuned the rules. Add real executive questions from "
          "pilot logs (`query_log` table) before treating these numbers as final."]
    (ROOT / "benchmark_report.md").write_text("\n".join(L) + "\n")
    print("wrote", ROOT / "benchmark_report.md")


if __name__ == "__main__":
    main()
