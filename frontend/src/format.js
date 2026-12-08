// Number formatting in Indian units (lakh / crore), written for quick reading.

export function inr(v, digits = 1) {
  if (v === null || v === undefined || Number.isNaN(v)) return "–";
  const n = Number(v);
  const sign = n < 0 ? "−" : "";
  const a = Math.abs(n);
  if (a >= 1e7) return `${sign}₹${(a / 1e7).toLocaleString("en-IN", { minimumFractionDigits: digits, maximumFractionDigits: digits })} Cr`;
  if (a >= 1e5) return `${sign}₹${(a / 1e5).toLocaleString("en-IN", { minimumFractionDigits: digits, maximumFractionDigits: digits })} L`;
  return `${sign}₹${Math.round(a).toLocaleString("en-IN")}`;
}

export function inrShort(v) {
  const a = Math.abs(v);
  if (a >= 1e7) return `₹${(v / 1e7).toFixed(a >= 1e9 ? 0 : 1)} Cr`;
  if (a >= 1e5) return `₹${(v / 1e5).toFixed(0)} L`;
  return `₹${Math.round(v)}`;
}

export function fmt(v, type) {
  if (v === null || v === undefined || v === "") return "–";
  switch (type) {
    case "inr": return inr(v, 2);
    case "inr_signed": return (v > 0 ? "+" : "") + inr(v, 2);
    case "pct": return `${Number(v).toFixed(1)}%`;
    case "pct_signed": return `${v > 0 ? "+" : ""}${Number(v).toFixed(1)}%`;
    case "int": return Math.round(v).toLocaleString("en-IN");
    case "days": return `${Math.round(v)} days`;
    case "date": return fmtDate(v);
    default: return String(v);
  }
}

export function fmtKpi(v, type) {
  if (type === "inr") return inr(v, 1);
  if (type === "inr_signed") return (v > 0 ? "+" : "") + inr(v, 1);
  if (type === "pct") return `${Math.round(v)}%`;
  if (type === "pct_signed") return `${v > 0 ? "+" : ""}${Number(v).toFixed(1)}%`;
  return fmt(v, type);
}

export function fmtDate(v) {
  const d = new Date(v);
  if (Number.isNaN(d.getTime())) return String(v);
  return d.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
}

export function seconds(ms) {
  if (ms < 1000) return `${(ms / 1000).toFixed(2)} s`;
  return `${(ms / 1000).toFixed(1)} s`;
}

export function greeting() {
  const h = new Date().getHours();
  return h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening";
}

export function toCsv(columns, rows) {
  const esc = (s) => `"${String(s ?? "").replace(/"/g, '""')}"`;
  const head = columns.map((c) => esc(c.label)).join(",");
  const body = rows.map((r) => columns.map((c) => esc(c.fmt === "inr" || c.fmt === "inr_signed" ? Math.round(r[c.key] ?? 0) : r[c.key])).join(","));
  return [head, ...body].join("\n");
}

export function modelName(m) {
  if (!m) return "";
  const s = m.toLowerCase();
  const size = (s.match(/(\d+(\.\d+)?)b\b/) || [])[1];
  if (s.includes("llama")) return `Llama 3${size ? ` ${size}B` : ""}`;
  return m;
}
