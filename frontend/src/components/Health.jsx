import React, { useEffect, useState } from "react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api } from "../api.js";

const LAYER_NAMES = {
  L0_direct: "Tapped a question (no AI)", L0_exact: "Exact match (no AI)", L0_rules: "Python classifier (no AI)",
  L0_followup: "Follow-up from context (no AI)", L0_guard: "Guardrail refusal (no AI)", L1_llm: "Small-model classifier",
};

export default function Health() {
  const [m, setM] = useState(null);
  const [err, setErr] = useState(null);
  const load = () => api.metrics().then(setM).catch(() => setErr("Could not load metrics."));
  useEffect(() => { load(); const t = setInterval(load, 15000); return () => clearInterval(t); }, []);
  if (err) return <main className="main"><div className="banner bad">{err}</div></main>;
  if (!m) return <main className="main"><div className="skeleton-block" /></main>;
  const t = m.totals;
  const stats = [
    ["Questions answered", t.questions],
    ["Answered without AI", `${t.no_ai_pct}%`],
    ["LLM calls", t.llm_calls],
    ["AI unavailable (rules used)", t.llm_failures],
    ["Median response", `${(t.p50_ms / 1000).toFixed(2)} s`],
    ["95th percentile", `${(t.p95_ms / 1000).toFixed(2)} s`],
    ["Tokens used", (t.prompt_tokens + t.completion_tokens).toLocaleString("en-IN")],
    ["Equiv. cost / 1,000 questions", `$${t.cost_per_1000_usd.toFixed(3)}`],
    ["Needed clarification", t.clarify],
    ["Safely declined", t.unsupported],
    ["Helpful / not helpful", `${t.thumbs_up} / ${t.thumbs_down}`],
    ["Errors", t.errors],
  ];
  return (
    <main className="main health">
      <section className="hello">
        <h1>Usage &amp; health</h1>
        <p>How questions are being answered, how often AI is needed, and the status of the language model.</p>
      </section>
      <div className="models">
        {m.llm.map((x) => (
          <div key={x.model} className={`model-card ${x.reachable && x.model_pulled && !x.circuit_open ? "up" : "down"}`}>
            <div className="model-role">Language model (Ollama)</div>
            <div className="model-name">{x.model}</div>
            <div className="model-status">
              <span className="status-dot" />{!x.reachable ? "Not reachable" : !x.model_pulled ? "Reachable, model not downloaded" :
                x.circuit_open ? "Paused after repeated failures" : "Ready"}
            </div>
            <div className="model-host">{x.host}</div>
          </div>
        ))}
        {m.classifier && (
          <div className={`model-card ${["model2vec", "fastembed"].includes(m.classifier.encoder) ? "up" : "note"}`}>
            <div className="model-role">Intent classifier (no AI call)</div>
            <div className="model-name">{m.classifier.encoder === "lsa" ? "Local LSA" : m.classifier.encoder}</div>
            <div className="model-status">{m.classifier.model}</div>
            <div className="model-host">
              Rules + TF-IDF/LSA + trained classifier on {m.classifier.examples} example phrasings.
              {m.classifier.encoder === "lsa" && " Model2Vec/FastEmbed could not be loaded, so the local fallback is in use."}
            </div>
          </div>
        )}
        <div className="model-card note">
          <div className="model-role">How AI is used</div>
          <p>Every question is matched by the local classifier (keyword rules, TF-IDF/LSA and a trained embedding model) and
            answered from approved queries – no AI involved. At 90% or more it answers, at 60–89% it asks you to confirm, and
            below 60% it asks you to rephrase. Llama 3 only writes "Why?" explanations. If it errors or times out twice in a
            row it is paused for a minute, and explanations fall back to facts-only summaries.</p>
        </div>
      </div>
      <div className="stats">
        {stats.map(([k, v]) => <div key={k} className="stat"><div className="stat-v">{v}</div><div className="stat-k">{k}</div></div>)}
      </div>
      <div className="health-grid">
        <div className="card">
          <h3>Which layer answered</h3>
          <ResponsiveContainer width="100%" height={Math.max(180, m.by_layer.length * 44)}>
            <BarChart data={m.by_layer.map((l) => ({ ...l, name: LAYER_NAMES[l.layer] || l.layer }))} layout="vertical"
              margin={{ left: 10, right: 20 }}>
              <CartesianGrid horizontal={false} stroke="#e2e8f0" />
              <XAxis type="number" allowDecimals={false} />
              <YAxis type="category" dataKey="name" width={220} tick={{ fontSize: "0.78rem" }} />
              <Tooltip />
              <Bar dataKey="n" name="Questions" fill="#2563eb" radius={[0, 4, 4, 0]} isAnimationActive={false} />
            </BarChart>
          </ResponsiveContainer>
        </div>
        <div className="card">
          <h3>Most asked</h3>
          <table className="plain">
            <thead><tr><th>Question</th><th className="num">Times</th><th className="num">Avg confidence</th></tr></thead>
            <tbody>{m.by_question.slice(0, 10).map((q) => (
              <tr key={q.question_id}><td>{q.question_id}</td><td className="num">{q.n}</td><td className="num">{q.avg_conf}</td></tr>
            ))}</tbody>
          </table>
        </div>
      </div>
      <div className="card">
        <h3>Recent questions</h3>
        <div className="table-scroll">
          <table className="plain">
            <thead><tr><th>Time</th><th>User</th><th>Question</th><th>Result</th><th>Layer</th><th className="num">Conf.</th>
              <th>Model</th><th className="num">Tokens</th><th className="num">ms</th><th>Feedback</th></tr></thead>
            <tbody>{m.recent.map((r) => (
              <tr key={r.id}>
                <td>{r.ts.slice(11, 19)}</td><td>{r.user_id}</td><td className="q">{r.question}</td>
                <td>{r.route}{r.question_id ? ` · ${r.question_id}` : ""}</td><td>{r.layer}</td>
                <td className="num">{r.confidence?.toFixed?.(2)}</td>
                <td>{r.models_used || "–"}{r.llm_failures ? " (failed)" : ""}</td><td className="num">{r.tokens}</td>
                <td className="num">{r.latency_ms}</td><td>{r.feedback === 1 ? "Helpful" : r.feedback === -1 ? "Not helpful" : ""}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      </div>
    </main>
  );
}