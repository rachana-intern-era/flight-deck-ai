import React from "react";
import { Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, Pie, PieChart, ResponsiveContainer,
  Tooltip, XAxis, YAxis, ReferenceLine } from "recharts";
import { fmt, inrShort } from "../format.js";

// Colour-blind-safe categorical palette with good contrast on white
export const PALETTE = ["#2563eb", "#f59e0b", "#0f766e", "#7c3aed", "#dc2626", "#64748b", "#06b6d4"];
const GOOD = "#16a34a", BAD = "#dc2626";

function tickFmt(fmtType) {
  return (v) => (fmtType?.startsWith("inr") ? inrShort(v) : fmtType?.startsWith("pct") ? `${v}%` : v);
}

function short(s, n = 18) { return typeof s === "string" && s.length > n ? s.slice(0, n - 1) + "…" : s; }

function Tip({ active, payload, label, fmts }) {
  if (!active || !payload?.length) return null;
  return (
    <div className="tip">
      <div className="tip-title">{label ?? payload[0]?.payload?.label}</div>
      {payload.map((p, i) => (
        <div key={i} className="tip-row">
          <i style={{ background: p.color || p.payload?.fill }} />{p.name}: <b>{fmt(p.value, fmts[p.dataKey] || "inr")}</b>
        </div>
      ))}
    </div>
  );
}

export default function Chart({ spec }) {
  if (!spec?.data?.length) return null;
  const series = spec.series || [];
  const fmts = Object.fromEntries(series.map((s) => [s.key, s.fmt]));
  const yfmt = tickFmt(series[0]?.fmt);
  const many = spec.data.length > 6;
  const angled = many || (spec.data.length > 3 && spec.data.some((d) => String(d[spec.x]).length > 13));
  const axisStyle = { fontSize: "0.78rem", fill: "#475569" };

  if (spec.type === "pie") {
    const s = series[0];
    return (
      <ResponsiveContainer width="100%" height={300}>
        <PieChart>
          <Pie data={spec.data} dataKey={s.key} nameKey="label" innerRadius="48%" outerRadius="80%" paddingAngle={1.5}
            label={({ label, percent }) => `${short(label, 16)} ${(percent * 100).toFixed(0)}%`} labelLine={false}
            isAnimationActive={false}>
            {spec.data.map((_, i) => <Cell key={i} fill={PALETTE[i % PALETTE.length]} stroke="#fff" strokeWidth={2} />)}
          </Pie>
          <Tooltip content={<Tip fmts={fmts} />} />
        </PieChart>
      </ResponsiveContainer>
    );
  }

  if (spec.type === "line") {
    return (
      <ResponsiveContainer width="100%" height={300}>
        <LineChart data={spec.data} margin={{ top: 10, right: 16, left: 4, bottom: 4 }}>
          <CartesianGrid stroke="#e2e8f0" vertical={false} />
          <XAxis dataKey={spec.x} tick={axisStyle} tickLine={false} axisLine={{ stroke: "#cbd5e1" }} />
          <YAxis tickFormatter={yfmt} tick={axisStyle} width={70} tickLine={false} axisLine={false} />
          <Tooltip content={<Tip fmts={fmts} />} />
          {series.length > 1 && <Legend wrapperStyle={{ fontSize: "0.8rem" }} />}
          {series.map((s, i) => (
            <Line key={s.key} type="monotone" dataKey={s.key} name={s.label} stroke={PALETTE[i % PALETTE.length]}
              strokeWidth={series.length > 1 ? 2.2 : 3} dot={{ r: series.length > 1 ? 2.5 : 4 }} isAnimationActive={false} />
          ))}
        </LineChart>
      </ResponsiveContainer>
    );
  }

  if (spec.type === "hbar" || spec.type === "diverging" || (spec.type === "bar" && many && series.length === 1)) {
    const h = Math.max(220, spec.data.length * 36 + 40);
    const div = spec.type === "diverging";
    return (
      <ResponsiveContainer width="100%" height={h}>
        <BarChart data={spec.data} layout="vertical" margin={{ top: 4, right: 24, left: 8, bottom: 4 }}>
          <CartesianGrid stroke="#e2e8f0" horizontal={false} />
          <XAxis type="number" tickFormatter={yfmt} tick={axisStyle} tickLine={false} axisLine={false} />
          <YAxis type="category" dataKey={spec.x} width={170} tick={axisStyle} tickFormatter={(v) => short(v, 24)}
            tickLine={false} axisLine={{ stroke: "#cbd5e1" }} />
          <Tooltip content={<Tip fmts={fmts} />} cursor={{ fill: "#eff6ff" }} />
          {div && <ReferenceLine x={0} stroke="#475569" />}
          {series.map((s, i) => (
            <Bar key={s.key} dataKey={s.key} name={s.label} fill={PALETTE[i]} radius={[0, 4, 4, 0]} barSize={22}
              isAnimationActive={false}>
              {div && spec.data.map((d, k) => <Cell key={k} fill={d[s.key] < 0 ? BAD : GOOD} />)}
            </Bar>
          ))}
        </BarChart>
      </ResponsiveContainer>
    );
  }

  return (
    <ResponsiveContainer width="100%" height={300}>
      <BarChart data={spec.data} margin={{ top: 10, right: 12, left: 4, bottom: angled ? 46 : 4 }}>
        <CartesianGrid stroke="#e2e8f0" vertical={false} />
        <XAxis dataKey={spec.x} tick={axisStyle} interval={0} tickFormatter={(v) => short(v, angled ? 16 : 20)}
          angle={angled ? -22 : 0} textAnchor={angled ? "end" : "middle"} height={angled ? 70 : 30} tickLine={false} axisLine={{ stroke: "#cbd5e1" }} />
        <YAxis tickFormatter={yfmt} tick={axisStyle} width={70} tickLine={false} axisLine={false} />
        <Tooltip content={<Tip fmts={fmts} />} cursor={{ fill: "#eff6ff" }} />
        {series.length > 1 && <Legend wrapperStyle={{ fontSize: "0.8rem" }} />}
        {series.map((s, i) => (
          <Bar key={s.key} dataKey={s.key} name={s.label} stackId={spec.stacked ? "a" : undefined}
            fill={series.length === 2 && !spec.stacked && i === 0 ? "#93c5fd" : PALETTE[i % PALETTE.length]}
            radius={spec.stacked ? 0 : [4, 4, 0, 0]} maxBarSize={56} isAnimationActive={false} />
        ))}
      </BarChart>
    </ResponsiveContainer>
  );
}