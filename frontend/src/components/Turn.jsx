import React, { useEffect, useState } from "react";
import { api } from "../api.js";
import { fmtDate, fmtKpi, modelName, seconds } from "../format.js";
import Chart from "./Chart.jsx";
import DataTable from "./DataTable.jsx";
import Explanation from "./Explanation.jsx";
import Icon from "./Icon.jsx";

const TONE_ICON = { good: "up", bad: "down", warn: "alert", info: "info" };

function speak(text) {
  if (!window.speechSynthesis) return;
  window.speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(text);
  u.rate = 0.95;
  u.lang = "en-IN";
  window.speechSynthesis.speak(u);
}


function TrustLine({ r }) {
  const ai = !r.answered_without_ai;
  const models = (r.llm?.models || []).map(modelName);
  const failed = !ai && r.llm?.failed_attempts?.length > 0;
  return (
    <div className="trust">
      <span className="verified" title={`Approved query: ${r.source?.query_id}`}><Icon name="checkCircle" /> Approved data</span>
      <span>Source: {r.source?.name}</span>
      <span>As of {fmtDate(r.source?.as_of)}</span>
      <span>Answered in {seconds(r.timing?.total_ms || 0)}</span>
      <span className={ai ? "ai-used" : failed ? "ai-down" : "no-ai"}
        title={failed ? r.llm.failed_attempts.map((a) => `${a.model}: ${a.error}`).join("\n") : undefined}>
        {ai ? `AI used: ${[...new Set(models)].join(", ")}`
          : failed ? "AI unavailable – answered from approved data only" : "No AI needed – calculated directly"}
      </span>
    </div>
  );
}

function Feedback({ logId }) {
  const [v, setV] = useState(0);
  if (!logId) return null;
  const send = (x) => { setV(x); api.feedback(logId, x).catch(() => {}); };
  return (
    <div className="feedback">
      {v === 0 ? (<>
        <span>Was this useful?</span>
        <button onClick={() => send(1)} aria-label="Yes, useful"><Icon name="thumbUp" /> Yes</button>
        <button onClick={() => send(-1)} aria-label="Not useful"><Icon name="thumbDown" /> No</button>
      </>) : <span>Thank you – your feedback helps us improve.</span>}
    </div>
  );
}

function AnswerCard({ r, onFollowUp }) {
  const [showDef, setShowDef] = useState(false);
  const say = () => speak([r.headline, ...(r.insights || []).slice(0, 3).map((i) => i.text)].join(". "));
  return (
    <article className={`card answer dom-${(r.domain || "").toLowerCase()}`}>
      <header className="card-head">
        <span className="dom-chip">{r.domain}</span>
        <h3>{r.title}</h3>
        <span className="period">{r.period_label}</span>
        <button className="icon-btn" onClick={say} title="Read this answer aloud" aria-label="Read aloud"><Icon name="volume" size="1.15rem" /></button>
      </header>
      <p className="headline">{r.headline}</p>
      {(r.scope_note || r.filters_applied?.length > 0) && (
        <div className="filters">
          {r.scope_note && <span className="pill scope-pill"><Icon name="lock" /> {r.scope_note}</span>}
          {r.filters_applied?.map((f) => <span key={f} className="pill">{f}</span>)}
        </div>
      )}
      {r.kpis?.length > 0 && (
        <div className="kpis">
          {r.kpis.map((k, i) => (
            <div key={i} className={`kpi tone-${k.tone || "none"}`}>
              <div className="kpi-label">{k.label}</div>
              <div className="kpi-value">{fmtKpi(k.value, k.fmt)}</div>
              {k.sub && <div className="kpi-sub">{k.sub}</div>}
            </div>
          ))}
        </div>
      )}
      <div className="viz">
        {r.chart && <div className="viz-chart"><Chart spec={r.chart} /></div>}
        {r.insights?.length > 0 && (
          <div className="viz-insights">
            <h4>What stands out</h4>
            <ul className="insights">
              {r.insights.map((i, k) => (
                <li key={k} className={`ins tone-${i.tone}`}><span className="ins-ico"><Icon name={TONE_ICON[i.tone] || "info"} /></span>{i.text}</li>
              ))}
            </ul>
          </div>
        )}
      </div>
      {r.explanation && <Explanation e={r.explanation} />}
      {r.notes?.length > 0 && <div className="notes">{r.notes.map((n, i) => <p key={i}><Icon name="info" /> {n}</p>)}</div>}
      {r.table?.rows?.length > 0 && <DataTable table={r.table} title={r.title} />}
      <footer className="card-foot">
        <TrustLine r={r} />
        <div className="foot-row">
          <button className="link" onClick={() => setShowDef(!showDef)}>{showDef ? "Hide" : "How is this calculated?"}</button>
          <Feedback logId={r.log_id} />
        </div>
        {showDef && <p className="definition"><b>Definition:</b> {r.metric_definition}</p>}
      </footer>
    </article>
  );
}

function ExplanationCard({ r, onFollowUp }) {
  return (
    <article className={`card answer dom-${(r.domain || "").toLowerCase()}`}>
      <header className="card-head">
        <span className="dom-chip">{r.domain}</span>
        <h3>Why? – {r.title}</h3>
        <span className="period">{r.period_label}</span>
        <button className="icon-btn" aria-label="Read aloud" title="Read aloud"
          onClick={() => speak([r.explanation.summary, ...r.explanation.facts].join(". "))}><Icon name="volume" size="1.15rem" /></button>
      </header>
      <Explanation e={r.explanation} big />
      {r.evidence_tables?.length > 0 && (
        <details className="evidence" open>
          <summary>The numbers behind this explanation</summary>
          <div className="evidence-grid">
            {r.evidence_tables.map((t, i) => <DataTable key={i} table={t} title={t.title} compact />)}
          </div>
        </details>
      )}
      <footer className="card-foot"><TrustLine r={r} /><div className="foot-row"><span /><Feedback logId={r.log_id} /></div></footer>
    </article>
  );
}

function MessageCard({ r, onPick }) {
  const isClarify = r.kind === "clarify";
  const opts = r.options || r.suggestions || [];
  const icon = { clarify: "help", unsupported: "info", denied: "lock", error: "alert" }[r.kind] || "info";
  return (
    <article className={`card message kind-${r.kind}`}>
      <p className="msg"><span className="msg-ico"><Icon name={icon} size="1.35rem" /></span>{r.message}</p>
      {r.confirm && <p className="muted">To be safe, I check with you when I'm less than 90% sure. Tap the right one, or rephrase your question.</p>}
      {opts.length > 0 && <div className="options">
        {opts.map((o, i) => (
          <button key={i} className="option" onClick={() => onPick(o)}>{o.label}<span><Icon name="arrowRight" /></span></button>
        ))}
      </div>}
    </article>
  );
}

function Pending() {
  const [secs, setSecs] = useState(0);
  useEffect(() => { const t = setInterval(() => setSecs((s) => s + 1), 1000); return () => clearInterval(t); }, []);
  const msg = secs < 4 ? "Looking up approved figures…"
    : secs < 20 ? "The AI is reading the figures to explain them…"
      : "The AI is writing the explanation. On this computer this can take a minute or two – the numbers are already checked.";
  return (
    <div className="card pending">
      <div className="dots"><i /><i /><i /></div>
      <div>{msg}{secs >= 4 && <span className="pending-secs"> ({secs} s)</span>}</div>
    </div>
  );
}

export default function Turn({ turn, onPick, onFollowUp }) {
  const r = turn.response;
  return (
    <div className="turn">
      <div className="you"><span>You asked</span>{turn.question}</div>
      {turn.pending ? (
        <Pending />
      ) : r.kind === "answer" ? <AnswerCard r={r} onFollowUp={onFollowUp} />
        : r.kind === "explanation" ? <ExplanationCard r={r} onFollowUp={onFollowUp} />
          : <MessageCard r={r} onPick={(o) => (o.follow_up ? onFollowUp({ question_id: o.question_id, params: o.params,
              explain: o.params?.explain }, o.label) : onPick(o))} />}
    </div>
  );
}