const BASE = import.meta.env.VITE_API_BASE || "";

async function req(path, opts = {}) {
  const r = await fetch(`${BASE}${path}`, {
    headers: { "Content-Type": "application/json" },
    ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (!r.ok) {
    const t = await r.text();
    throw new Error(t || r.statusText);
  }
  return r.json();
}

export const api = {
  users: () => req("/api/users"),
  catalog: (u) => req(`/api/catalog?user_id=${u}`),
  kpis: (u) => req(`/api/kpis?user_id=${u}`),
  ask: (body) => req("/api/ask", { method: "POST", body }),
  feedback: (log_id, value) => req("/api/feedback", { method: "POST", body: { log_id, value } }),
  reset: (session_id) => req("/api/session/reset", { method: "POST", body: { session_id } }),
  metrics: () => req("/api/metrics"),
  health: () => req("/api/health"),
};
