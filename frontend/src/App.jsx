import React, { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api.js";
import { fmtDate, greeting } from "./format.js";
import AskBar from "./components/AskBar.jsx";
import Turn from "./components/Turn.jsx";
import Health from "./components/Health.jsx";
import Icon from "./components/Icon.jsx";

const SIZES = [
  { id: "m", label: "A", px: 17, title: "Standard text" },
  { id: "l", label: "A", px: 19, title: "Large text" },
  { id: "xl", label: "A", px: 22, title: "Extra large text" },
];

const newSession = () => (crypto.randomUUID ? crypto.randomUUID() : String(Math.random()).slice(2));

export default function App() {
  const [users, setUsers] = useState([]);
  const [userId, setUserId] = useState(localStorage.getItem("fd_user") || "ceo");
  const [catalog, setCatalog] = useState(null);
  const [kpis, setKpis] = useState(null);
  const [thread, setThread] = useState([]);
  const [sessionId, setSessionId] = useState(newSession);
  const [size, setSize] = useState(() => {
    try { return localStorage.getItem("fd_size") || "l"; } catch { return "l"; }
  });
  const [view, setView] = useState("ask");
  const [error, setError] = useState(null);
  const endRef = useRef(null);
  const busy = thread.some((t) => t.pending);
  const user = users.find((u) => u.id === userId);

  useEffect(() => {
    document.documentElement.style.fontSize = `${SIZES.find((s) => s.id === size).px}px`;
    try { localStorage.setItem("fd_size", size); } catch { /* storage unavailable */ }
  }, [size]);

  useEffect(() => { api.users().then(setUsers).catch(() => setError("The Flight Deck service is not reachable.")); }, []);

  useEffect(() => {
    try { localStorage.setItem("fd_user", userId); } catch { /* ignore */ }
    setCatalog(null); setKpis(null);
    api.catalog(userId).then(setCatalog).catch(() => setError("The Flight Deck service is not reachable."));
    api.kpis(userId).then(setKpis).catch(() => {});
  }, [userId]);

  useEffect(() => { endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" }); }, [thread.length]);

  const ask = useCallback(async (text, action = null, displayText = null) => {
    const id = newSession();
    setThread((t) => [...t, { id, question: displayText || text, pending: true }]);
    try {
      const res = await api.ask({ text: text || "", session_id: sessionId, user_id: userId, action });
      setThread((t) => t.map((x) => (x.id === id ? { ...x, pending: false, response: res } : x)));
    } catch (e) {
      setThread((t) => t.map((x) => (x.id === id ? { ...x, pending: false,
        response: { kind: "error", message: "I couldn't reach the data service. Please try again in a moment." } } : x)));
    }
  }, [sessionId, userId]);

  const pickQuestion = (q) => ask("", { question_id: q.question_id, params: q.params || {} }, q.label);
  const followUp = (f, label) => ask("", { follow_up: true, ...f }, label);

  const reset = () => {
    api.reset(sessionId).catch(() => {});
    setThread([]);
    setSessionId(newSession());
  };

  const switchUser = (id) => { reset(); setUserId(id); };
  const firstName = user?.name?.split(" ")[0];

  return (
    <div className="app">
      <header className="topbar">
        <div className="bar-row">
          <div className="brand">
            <span className="logo-1i" aria-hidden>1I</span>
            <div>
              <div className="brand-name">Flight Deck</div>
              <div className="brand-sub">Ask about Sales, Revenue &amp; Billing · approved data only</div>
            </div>
          </div>
          <div className="top-right">
            {user && (
              <div className="who">
                <div className="who-name">{user.name}</div>
                <div className="who-title">{user.title}</div>
              </div>
            )}
            <label className="role">
              <span className="sr">Viewing as</span>
              <select value={userId} onChange={(e) => switchUser(e.target.value)} aria-label="Viewing as">
                {users.map((u) => <option key={u.id} value={u.id}>{u.name} – {u.title}</option>)}
              </select>
            </label>
          </div>
        </div>
        <div className="nav-row">
          <nav className="tabs" aria-label="Views">
            <button className={view === "ask" ? "tab active" : "tab"} onClick={() => setView("ask")}>Ask</button>
            <button className={view === "health" ? "tab active" : "tab"} onClick={() => setView("health")}>Usage &amp; health</button>
          </nav>
          <div className="nav-tools">
            {catalog && <span className="asof" title="All figures are as of this date">Data as of <b>{fmtDate(catalog.as_of)}</b></span>}
            <div className="sizes" role="group" aria-label="Text size">
              {SIZES.map((s, i) => (
                <button key={s.id} title={s.title} aria-pressed={size === s.id}
                  className={size === s.id ? "size on" : "size"} style={{ fontSize: `${0.8 + i * 0.22}rem` }}
                  onClick={() => setSize(s.id)}>{s.label}</button>
              ))}
            </div>
          </div>
        </div>
      </header>

      {error && <div className="banner bad">{error}</div>}

      {view === "health" ? <Health /> : (
        <main className="main">
          <section className="hello">
            <div>
              <h1>{greeting()}{firstName ? `, ${firstName}` : ""}.</h1>
              <p>Ask a question in your own words. Every number comes from approved company data.</p>
              {kpis?.scope_note && <span className="scope">{kpis.scope_note}</span>}
            </div>
          </section>

          <section className="thread" aria-live="polite">
            <div className="turn">
              <div className="bot">
                Hello! Ask me anything about our <b>sales pipeline</b>, <b>revenue</b> or <b>billing</b>, in your own
                words. Type it below or tap the microphone to speak. I answer only from approved company data, and I'll
                check with you if I'm not sure what you mean.
              </div>
            </div>
          {thread.length > 0 && (
            <>
              <div className="thread-head">
                <span />
                <button className="link" onClick={reset}><Icon name="refresh" /> Start a new conversation</button>
              </div>
              {thread.map((t) => (
                <Turn key={t.id} turn={t} onPick={pickQuestion} onFollowUp={followUp} onAsk={ask} />
              ))}
              <div ref={endRef} />
            </>
          )}
          </section>
        </main>
      )}

      {view === "ask" && <AskBar onAsk={(t) => ask(t)} busy={busy} hasThread={thread.length > 0} />}
    </div>
  );
}