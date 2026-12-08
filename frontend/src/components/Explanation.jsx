import React from "react";
import { modelName as model } from "../format.js";


export default function Explanation({ e, big }) {
  if (!e) return null;
  const ai = e.generated_by === "ai";
  return (
    <section className={`explain ${big ? "big" : ""}`}>
      <h4>What this means</h4>
      {e.summary && <p className="explain-summary">{e.summary}</p>}
      <div className="explain-grid">
        {e.facts?.length > 0 && (
          <div className="ex-block facts">
            <h5>What the data shows</h5>
            <ul>{e.facts.map((f, i) => <li key={i}>{f}</li>)}</ul>
          </div>
        )}
        {e.possible_reasons?.length > 0 && (
          <div className="ex-block reasons">
            <h5>Possible reasons – to be confirmed</h5>
            <ul>{e.possible_reasons.map((f, i) => <li key={i}>{f}</li>)}</ul>
          </div>
        )}
        {e.next_steps?.length > 0 && (
          <div className="ex-block steps">
            <h5>Suggested next steps</h5>
            <ul>{e.next_steps.map((f, i) => <li key={i}>{f}</li>)}</ul>
          </div>
        )}
      </div>
      {e.data_needed?.length > 0 && <p className="ex-needed"><b>To confirm the reasons we would need:</b> {e.data_needed.join(" ")}</p>}
      <p className="ex-foot">
        {ai ? <>Written by AI ({model(e.model)}) using only the approved figures above. Reasons are suggestions, not facts.
          {e.cached && " Shown instantly from an earlier identical request."}</>
          : <>{e.note}</>}
        {e.removed_statements > 0 && <> · {e.removed_statements} statement{e.removed_statements > 1 ? "s were" : " was"} removed because{" "}
          {e.removed_statements > 1 ? "they" : "it"} quoted numbers that are not in the data.</>}
      </p>
    </section>
  );
}