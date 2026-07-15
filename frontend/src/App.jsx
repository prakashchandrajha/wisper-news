import { useRef, useState, useEffect } from "react";

const MODELS = ["tiny", "base", "small", "medium", "large", "turbo"];

export default function App() {
  const [url, setUrl] = useState("");
  const [model, setModel] = useState("base");
  const [status, setStatus] = useState("idle"); // idle | starting | streaming | done | error
  const [statusMsg, setStatusMsg] = useState("");
  const [chunks, setChunks] = useState([]);
  const [fullText, setFullText] = useState("");
  const [lang, setLang] = useState("");
  const [elapsed, setElapsed] = useState(0);
  const [error, setError] = useState("");

  const jobIdRef = useRef(null);
  const esRef = useRef(null);
  const bottomRef = useRef(null);
  const startRef = useRef(0);
  const timerRef = useRef(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [chunks]);

  useEffect(() => () => stop(), []);

  useEffect(() => {
    if (status === "streaming" || status === "starting") {
      timerRef.current = setInterval(() => {
        setElapsed(Math.floor((Date.now() - startRef.current) / 1000));
      }, 1000);
      return () => clearInterval(timerRef.current);
    }
    clearInterval(timerRef.current);
  }, [status]);

  async function start() {
    if (!url.trim()) {
      setError("Please enter a YouTube URL.");
      return;
    }
    stop();
    setError("");
    setChunks([]);
    setFullText("");
    setLang("");
    setElapsed(0);
    setStatus("starting");
    setStatusMsg("starting job...");
    startRef.current = Date.now();

    try {
      const res = await fetch("/api/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url, model, window: 20 }),
      });
      const data = await res.json();
      if (data.error) {
        setError(data.error);
        setStatus("error");
        return;
      }
      jobIdRef.current = data.job_id;
      openStream(data.job_id);
    } catch (e) {
      setError("Failed to contact backend: " + e.message);
      setStatus("error");
    }
  }

  function openStream(jobId) {
    const es = new EventSource(`/api/stream?job=${jobId}`);
    esRef.current = es;

    es.onopen = () => {
      setStatus("streaming");
      setStatusMsg("streaming & transcribing...");
    };

    es.onmessage = (ev) => {
      let msg;
      try {
        msg = JSON.parse(ev.data);
      } catch {
        return;
      }
      if (msg.type === "text") {
        const text = msg.text || "";
        setChunks((c) => [...c, { text, lang: msg.language, id: Date.now() + Math.random() }]);
        setFullText((t) => (t ? t + " " : "") + text);
        if (msg.language) setLang(msg.language);
      } else if (msg.type === "status") {
        setStatusMsg(msg.message);
      } else if (msg.type === "error") {
        setError(msg.message);
        setStatus("error");
      }
    };

    es.addEventListener("end", () => {
      setStatus("done");
      setStatusMsg("finished");
      es.close();
    });

    es.onerror = () => {
      if (status !== "done") setStatusMsg("connection closed");
      es.close();
    };
  }

  function stop() {
    if (esRef.current) {
      esRef.current.close();
      esRef.current = null;
    }
    if (jobIdRef.current) {
      fetch("/api/stop", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ job_id: jobIdRef.current }),
      }).catch(() => {});
      jobIdRef.current = null;
    }
    clearInterval(timerRef.current);
    if (status === "streaming" || status === "starting") setStatus("idle");
  }

  function copyAll() {
    navigator.clipboard.writeText(fullText).then(() => {
      setStatusMsg("copied to clipboard");
    });
  }

  function download() {
    const blob = new Blob([fullText], { type: "text/plain" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "transcript.txt";
    a.click();
    URL.revokeObjectURL(a.href);
  }

  const live = status === "streaming" || status === "starting";
  const fmt = (s) => `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;

  return (
    <div className="app">
      <header className="header">
        <h1>🎙️ Whisper Live Transcribe</h1>
        <p>Convert any YouTube video to text, live in your browser.</p>
      </header>

      <section className="controls">
        <input
          type="text"
          className="url-input"
          placeholder="Paste YouTube URL..."
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          disabled={live}
        />
        <select value={model} onChange={(e) => setModel(e.target.value)} disabled={live}>
          {MODELS.map((m) => (
            <option key={m} value={m}>{m}</option>
          ))}
        </select>
        {!live ? (
          <button className="btn start" onClick={start}>Start</button>
        ) : (
          <button className="btn stop" onClick={stop}>Stop</button>
        )}
      </section>

      <section className="status-bar">
        <span className={`dot ${status}`}></span>
        <span className="status-text">{statusMsg || "idle"}</span>
        <span className="meta">
          {lang && <span className="badge">🌐 {lang}</span>}
          {live && <span className="badge">⏱ {fmt(elapsed)}</span>}
          {chunks.length > 0 && <span className="badge">📝 {chunks.length}</span>}
        </span>
        {error && <span className="error-text">⚠ {error}</span>}
      </section>

      {chunks.length > 0 && (
        <section className="actions">
          <button className="btn ghost" onClick={copyAll}>Copy</button>
          <button className="btn ghost" onClick={download}>Download .txt</button>
        </section>
      )}

      <section className="transcript">
        {chunks.length === 0 ? (
          <div className="placeholder">
            {live ? "Waiting for audio..." : "Transcript will appear here."}
          </div>
        ) : (
          chunks.map((c) => (
            <p key={c.id} className="chunk">
              {c.lang && <span className="lang">{c.lang}</span>}
              {c.text}
            </p>
          ))
        )}
        <div ref={bottomRef} />
      </section>
    </div>
  );
}
