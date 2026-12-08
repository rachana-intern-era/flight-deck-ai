import React, { useState } from "react";
import { fmt, toCsv } from "../format.js";
import Icon from "./Icon.jsx";

const BADGE = {
  "Below target": "bad", "At risk": "warn", "On track": "good", High: "bad", Medium: "warn",
  Overdue: "bad", Paid: "good", "Not yet due": "info", "Partially paid": "warn", "Pending approval": "info",
  Disputed: "bad", Sent: "info", "Partially Paid": "warn",
};

export default function DataTable({ table, title, compact }) {
  const [all, setAll] = useState(false);
  const [sort, setSort] = useState(null);
  const limit = compact ? 6 : 8;
  let rows = [...table.rows];
  if (sort) {
    rows.sort((a, b) => {
      const x = a[sort.key], y = b[sort.key];
      const c = typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y));
      return sort.dir * c;
    });
  }
  const shown = all ? rows : rows.slice(0, limit);
  const columns = compact ? table.columns.slice(0, 3) : table.columns;
  const download = () => {
    const blob = new Blob([toCsv(table.columns, table.rows)], { type: "text/csv" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `${(title || "flightdeck").replace(/\W+/g, "_").toLowerCase()}.csv`;
    a.click();
  };
  const numeric = (c) => ["inr", "inr_signed", "pct", "pct_signed", "int", "days"].includes(c.fmt);
  return (
    <div className={`table-wrap ${compact ? "compact" : ""}`}>
      {compact && <h5>{title}</h5>}
      <div className="table-scroll">
        <table>
          <thead>
            <tr>
              {columns.map((c) => (
                <th key={c.key} className={numeric(c) ? "num" : ""}>
                  <button className="th-btn" onClick={() => setSort({ key: c.key, dir: sort?.key === c.key ? -sort.dir : -1 })}>
                    {c.label}{sort?.key === c.key ? (sort.dir < 0 ? " ▾" : " ▴") : ""}
                  </button>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {shown.map((r, i) => (
              <tr key={i}>
                {columns.map((c) => {
                  const v = r[c.key];
                  const neg = (c.fmt === "inr_signed" || c.fmt === "pct_signed") && v < 0;
                  const pos = (c.fmt === "inr_signed" || c.fmt === "pct_signed") && v > 0;
                  return (
                    <td key={c.key} className={`${numeric(c) ? "num" : ""} ${neg ? "neg" : ""} ${pos ? "pos" : ""}`}>
                      {c.fmt === "badge" ? <span className={`badge b-${BADGE[v] || "info"}`}>{v}</span> : fmt(v, c.fmt)}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {!compact && (
        <div className="table-actions">
          {rows.length > limit && (
            <button className="link" onClick={() => setAll(!all)}>{all ? "Show fewer rows" : `Show all ${rows.length} rows`}</button>
          )}
          <button className="link" onClick={download}><Icon name="download" /> Download as spreadsheet (CSV)</button>
        </div>
      )}
    </div>
  );
}