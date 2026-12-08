import React, { useEffect, useRef, useState } from "react";
import Icon from "./Icon.jsx";


export default function AskBar({ onAsk, busy, hasThread }) {
  const [text, setText] = useState("");
  const [listening, setListening] = useState(false);
  const recRef = useRef(null);
  const inputRef = useRef(null);
  const SR = typeof window !== "undefined" && (window.SpeechRecognition || window.webkitSpeechRecognition);


  const submit = (e) => {
    e?.preventDefault();
    const q = text.trim();
    if (!q || busy) return;
    onAsk(q);
    setText("");
  };

  const toggleMic = () => {
    if (!SR) return;
    if (listening) { recRef.current?.stop(); return; }
    const rec = new SR();
    rec.lang = "en-IN";
    rec.interimResults = true;
    rec.onresult = (ev) => setText(Array.from(ev.results).map((r) => r[0].transcript).join(" "));
    rec.onend = () => { setListening(false); inputRef.current?.focus(); };
    rec.onerror = () => setListening(false);
    recRef.current = rec;
    setListening(true);
    rec.start();
  };

  return (
    <form className={`askbar ${hasThread ? "docked" : ""}`} onSubmit={submit}>
      <div className="askbar-inner">
        <label htmlFor="ask" className="sr">Ask a question</label>
        <input id="ask" ref={inputRef} value={text} onChange={(e) => setText(e.target.value)} maxLength={300}
          placeholder={listening ? "Listening… speak your question" : "Type your question in your own words…"}
          autoComplete="off" />
        {SR && (
          <button type="button" className={`mic ${listening ? "on" : ""}`} onClick={toggleMic}
            aria-label={listening ? "Stop listening" : "Speak your question"} title="Speak your question">
            <Icon name={listening ? "stop" : "mic"} size="1.3rem" />
          </button>
        )}
        <button className="ask-btn" disabled={busy || !text.trim()}>{busy ? "Working…" : "Ask"}</button>
      </div>
    </form>
  );
}