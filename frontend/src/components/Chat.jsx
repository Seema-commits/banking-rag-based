import { useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { api } from "../api.js";
import { availableVoices, isStopCommand, plainText, speak, speechSupported, stopSpeaking } from "../speech.js";
import { recordingSupported, useRecorder } from "../useRecorder.js";

const newId = () => globalThis.crypto?.randomUUID?.() ?? String(Date.now() + Math.random());
const clock = (s) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
const READ_ALOUD_KEY = "ibg.readAloud";
const SHORT_KEY = "ibg.shortNarration";
const VOICE_KEY = "ibg.voiceName";

function stored(key, fallback) {
  try {
    return localStorage.getItem(key) ?? fallback;
  } catch {
    return fallback;
  }
}
function remember(key, value) {
  try {
    localStorage.setItem(key, value);
  } catch {
    /* the choice just isn't remembered */
  }
}
const plainTitle = (t) => t.replace(/<[^>]*>/g, "").replace(/\s+/g, " ").trim();

// Raw HTML is never rendered (safer), so turn stray <br> tags from the LLM into plain separators.
const cleanAnswer = (text) => text.replace(/<br\s*\/?>/gi, " ");

// Wide tables scroll inside the bubble instead of stretching it.
const markdownComponents = {
  table: ({ node, ...props }) => (
    <div className="table-wrap">
      <table {...props} />
    </div>
  ),
};

function Feedback({ message, onRate }) {
  if (!message.messageId) return null;
  if (message.rating) {
    return <p className="feedback-done">Thanks for your feedback.</p>;
  }
  return (
    <div className="feedback" aria-label="Was this answer helpful?">
      <button type="button" className="icon" title="Helpful" onClick={() => onRate(message, "up")}>
        👍
      </button>
      <button type="button" className="icon" title="Not helpful" onClick={() => onRate(message, "down")}>
        👎
      </button>
    </div>
  );
}

// What the assistant is doing, shown while waiting (agent step names from the server).
const STEP_LABELS = {
  translate: "Understanding your question…",
  localize: "Preparing the answer in your language…",
  contextualize: "Understanding your question…",
  retrieve: "Searching the documents…",
  grade: "Checking what I found…",
  rewrite_query: "Trying a different search…",
  web_search: "Searching official websites…",
  generate: "Writing the answer…",
  check_grounding: "Verifying the answer against the sources…",
};

const TIMING_LABELS = {
  rewrite: "follow-up",
  retrieval: "document search",
  grade: "check",
  query_rewrite: "search retry",
  web_search: "web search",
  generate: "answer",
  grounding: "verify",
  translate_in: "translate question",
  translate_out: "translate answer",
};

const seconds = (ms) => `${(ms / 1000).toFixed(1)} s`;

// "Answered in 3.4 s"; hover for the server time and the time per agent step.
function ResponseTime({ message }) {
  if (message.elapsedMs == null) return null;
  const steps = Object.entries(message.timings || {})
    .filter(([, ms]) => ms > 0)
    .map(([step, ms]) => `${TIMING_LABELS[step] || step} ${seconds(ms)}`);
  const detail = [`server ${seconds(message.latencyMs || 0)}`, ...steps].join(" · ");
  return (
    <p className="response-time" title={detail}>
      Answered in {seconds(message.elapsedMs)}
      {message.cached && " (cached)"}
      <span className="response-detail"> ({detail})</span>
    </p>
  );
}

function Suggestions({ items, onPick, disabled }) {
  if (!items?.length) return null;
  return (
    <div className="suggestions">
      {items.map((q) => (
        <button key={q} type="button" className="suggestion" onClick={() => onPick(q)} disabled={disabled}>
          {q}
        </button>
      ))}
    </div>
  );
}

// A document source: file and page, with the bank it belongs to (none = general guidance for every
// bank), the document's date, and a link to where it was published when the admin gave one.
function SourceChip({ source: s, n }) {
  const label = [`[${n}] ${s.filename}, p. ${s.page}`, s.bank, s.doc_date].filter(Boolean).join(" · ");
  const title = s.bank ? `${s.bank} document` : "General guidance that applies to all banks";
  return s.link ? (
    <a className="source" href={s.link} target="_blank" rel="noopener noreferrer" title={`${title}: ${s.link}`}>
      {label} ↗
    </a>
  ) : (
    <span className="source" title={title}>{label}</span>
  );
}

export default function Chat() {
  // Each message: { role, content, sources?, notice?, outcome?, messageId?, rating?, error? }
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [step, setStep] = useState(null); // current agent step while waiting
  const [draft, setDraft] = useState(""); // answer text streaming in, before it is checked
  const sessionId = useRef(null); // conversation id; the server keeps the history
  const [canRecord] = useState(recordingSupported); // the microphone needs HTTPS and a recent browser
  const canSpeak = speechSupported();
  const [voiceLang, setVoiceLang] = useState("auto"); // "auto", "en" or "hi": the language spoken
  const [voiceStatus, setVoiceStatus] = useState(null); // { type: "busy" | "error" | "info", text }
  const [speakingId, setSpeakingId] = useState(null); // the answer being read aloud
  const [readAloud, setReadAloud] = useState(() => {
    try {
      return localStorage.getItem(READ_ALOUD_KEY) !== "off";
    } catch {
      return true;
    }
  });
  const [shortNarration, setShortNarration] = useState(() => stored(SHORT_KEY, "on") !== "off");
  const [voiceName, setVoiceName] = useState(() => stored(VOICE_KEY, ""));
  const [voices, setVoices] = useState([]);
  const narration = useRef(0); // bumped on every start and stop, so a slow summary can't start late
  const recorder = useRecorder({
    maxSeconds: 30,
    onDone: handleRecording,
    onError: (text) => setVoiceStatus({ type: "error", text }),
  });
  const [starters, setStarters] = useState([]); // example questions for the empty screen
  const bottomRef = useRef(null);

  function newChat() {
    stopSpeaking();
    setSpeakingId(null);
    sessionId.current = null;
    setMessages([]);
  }

  useEffect(() => () => stopSpeaking(), []);
  useEffect(() => {
    availableVoices().then(setVoices);
  }, []);

  function startVoice() {
    stopNarration();
    setVoiceStatus(null);
    recorder.start();
  }

  async function handleRecording(blob) {
    if (blob.size < 1000) {
      setVoiceStatus({ type: "error", text: "That was too short. Tap the microphone and ask your question." });
      return;
    }
    setVoiceStatus({ type: "busy", text: "Turning your speech into text…" });
    try {
      const heard = await api.transcribe(blob, voiceLang);
      setVoiceStatus(null);
      await ask(heard.text, { voice: true, language: heard.language });
    } catch (err) {
      setVoiceStatus({ type: "error", text: err.message });
    }
  }

  async function listenTo(id, markdown) {
    narration.current += 1;
    const mine = narration.current;
    if (speakingId === id) {
      stopSpeaking();
      setSpeakingId(null);
      return;
    }
    setSpeakingId(id);
    let text = plainText(markdown);
    if (shortNarration) {
      try {
        text = (await api.spokenSummary(text)).text; // a 2-3 sentence version; the full answer stays on screen
      } catch {
        /* the full answer is read instead */
      }
      if (narration.current !== mine) return; // stopped or replaced while the summary was being written
    }
    const result = await speak(text, { voiceName });
    setSpeakingId((current) => (current === id ? null : current));
    if (result === "no-voice") {
      setVoiceStatus({
        type: "info",
        text: "This device has no voice for that language, so the answer is shown as text only.",
      });
    }
  }

  function stopNarration() {
    narration.current += 1;
    stopSpeaking();
    setSpeakingId(null);
  }

  function toggleReadAloud(on) {
    setReadAloud(on);
    if (!on) {
      stopSpeaking();
      setSpeakingId(null);
    }
    remember(READ_ALOUD_KEY, on ? "on" : "off");
  }

  function toggleShort(on) {
    setShortNarration(on);
    remember(SHORT_KEY, on ? "on" : "off");
  }

  function chooseVoice(name) {
    setVoiceName(name);
    remember(VOICE_KEY, name);
  }

  async function rate(message, rating) {
    const comment = rating === "down" ? window.prompt("What was wrong? (optional)") : null;
    try {
      await api.feedback(message.messageId, rating, comment);
      setMessages((prev) => prev.map((m) => (m === message ? { ...m, rating } : m)));
    } catch {
      /* feedback is best-effort */
    }
  }

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, loading]);

  useEffect(() => {
    api.suggestions().then(setStarters).catch(() => setStarters([]));
  }, []);

  function send(e) {
    e.preventDefault();
    ask(input);
  }

  async function ask(text, opts = {}) {
    const question = text.trim();
    if (!question || loading) return;
    stopNarration();
    if (isStopCommand(question)) {
      // "stop" quiets the assistant; it isn't a banking question
      setInput("");
      setVoiceStatus({ type: "info", text: "Stopped." });
      return;
    }
    const msgId = newId();

    setMessages((prev) => [...prev, { role: "user", content: question }]);
    setInput("");
    setLoading(true);
    try {
      const started = performance.now();
      const res = await api.chatStream(
        question,
        sessionId.current,
        (name) => {
          setStep(name);
          if (name === "generate") setDraft(""); // a new (or rewritten) answer starts
        },
        (text) => setDraft((d) => d + text),
        { voice: opts.voice, language: opts.language }
      );
      const elapsedMs = performance.now() - started;
      sessionId.current = res.session_id;
      setMessages((prev) => [
        ...prev,
        {
          id: msgId,
          role: "assistant",
          content: res.answer,
          sources: res.sources,
          notice: res.notice,
          outcome: res.outcome,
          suggestions: res.suggestions,
          elapsedMs,
          latencyMs: res.latency_ms,
          cached: res.cached,
          timings: res.timings,
          messageId: res.message_id,
        },
      ]);
      if (opts.voice && readAloud) listenTo(msgId, res.answer); // a spoken question gets a spoken answer
    } catch (err) {
      setMessages((prev) => [
        ...prev,
        { role: "assistant", content: err.message, error: true },
      ]);
    } finally {
      setLoading(false);
      setStep(null);
      setDraft("");
    }
  }

  function onKeyDown(e) {
    if (e.key === "Enter" && !e.shiftKey) send(e);
  }

  return (
    <section className="chat">
      <div className="messages">
        {messages.length === 0 && (
          <div className="empty">
            <h2>Ask a question about banking in India</h2>
            <p>Answers come from RBI guidance and bank documents, with sources. Name a bank and I'll tell you what I have for it.{canRecord && " You can also tap the microphone and ask in English or Hindi."} Try one of these:</p>
            <Suggestions items={starters} onPick={ask} disabled={loading} />
          </div>
        )}
        {messages.map((m, i) => (
          <div key={i} className={`msg ${m.role}${m.error ? " error" : ""}`}>
            <div className="bubble">
              {m.role === "assistant" && !m.error ? (
                <ReactMarkdown remarkPlugins={[remarkGfm]} components={markdownComponents}>
                  {cleanAnswer(m.content)}
                </ReactMarkdown>
              ) : (
                <p>{m.content}</p>
              )}
              <Suggestions items={m.suggestions} onPick={ask} disabled={loading} />
              {m.notice && <p className="notice">{m.notice}</p>}
              {m.role === "assistant" && !m.error && canSpeak && (
                <button type="button" className="icon listen" title={speakingId === m.id ? "Stop reading" : "Read aloud"}
                  aria-label={speakingId === m.id ? "Stop reading" : "Read this answer aloud"}
                  onClick={() => listenTo(m.id, m.content)}>
                  {speakingId === m.id ? "⏹" : "🔊"}
                </button>
              )}
              {m.role === "assistant" && !m.error && <Feedback message={m} onRate={rate} />}
              {m.role === "assistant" && !m.error && <ResponseTime message={m} />}
              {m.sources?.length > 0 && (
                <div className="sources">
                  <span>Sources:</span>
                  {m.sources.map((s, j) =>
                    s.url ? (
                      <a key={s.url} className="source" href={s.url} target="_blank" rel="noopener noreferrer" title={s.url}>
                        [{j + 1}] 🌐 {plainTitle(s.filename).length > 45 ? `${plainTitle(s.filename).slice(0, 45)}…` : plainTitle(s.filename)}
                      </a>
                    ) : (
                      <SourceChip key={`${s.doc_id}-${s.page}`} source={s} n={j + 1} />
                    )
                  )}
                </div>
              )}
            </div>
          </div>
        ))}
        {loading && (
          <div className="msg assistant">
            {draft ? (
              <div className="bubble draft">
                <ReactMarkdown remarkPlugins={[remarkGfm]} components={markdownComponents}>
                  {cleanAnswer(draft)}
                </ReactMarkdown>
                <p className="draft-status">{STEP_LABELS[step] || "Writing the answer…"}</p>
              </div>
            ) : (
              <div className="bubble typing">{STEP_LABELS[step] || "Thinking…"}</div>
            )}
          </div>
        )}
        <div ref={bottomRef} />
      </div>

      <form className="composer" onSubmit={send}>
        {messages.length > 0 && (
          <button type="button" className="link new-chat" onClick={newChat} disabled={loading}>
            New chat
          </button>
        )}
        <textarea
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={onKeyDown}
          placeholder={recorder.recording ? "Listening…" : "Ask a question… (Enter to send, Shift+Enter for a new line)"}
          rows={2}
          maxLength={2000}
          disabled={recorder.recording}
        />
        {canRecord &&
          (recorder.recording ? (
            <>
              <button type="button" className="mic recording" onClick={recorder.stop} aria-label="Stop and send your question">
                ⏹ Stop
              </button>
              <button type="button" className="link" onClick={recorder.cancel}>
                Cancel
              </button>
            </>
          ) : (
            <button type="button" className="mic" onClick={startVoice} disabled={loading || voiceStatus?.type === "busy"}
              aria-label="Ask by voice" title="Ask by voice (English or Hindi)">
              🎤
            </button>
          ))}
        <button type="submit" disabled={loading || recorder.recording || !input.trim()}>
          Send
        </button>
      </form>
      {(canRecord || voiceStatus) && (
        <div className="voice-bar">
          <p className={`voice-status ${voiceStatus?.type || ""}`} role="status" aria-live="polite">
            {recorder.recording
              ? `● Listening… ${clock(recorder.seconds)} (tap Stop when you finish)`
              : voiceStatus?.text || ""}
          </p>
          {canRecord && (
            <div className="voice-options">
              <label>
                Spoken language{" "}
                <select id="voice-language" value={voiceLang} onChange={(e) => setVoiceLang(e.target.value)} disabled={recorder.recording}>
                  <option value="auto">Auto</option>
                  <option value="en">English</option>
                  <option value="hi">हिन्दी</option>
                </select>
              </label>
              {canSpeak && (
                <label>
                  <input id="short-narration" type="checkbox" checked={shortNarration} onChange={(e) => toggleShort(e.target.checked)} /> Short
                  spoken summary
                </label>
              )}
              {canSpeak && voices.length > 0 && (
                <label>
                  Voice{" "}
                  <select id="voice-name" value={voiceName} onChange={(e) => chooseVoice(e.target.value)}>
                    <option value="">Auto (female)</option>
                    {voices.map((v) => (
                      <option key={v.name} value={v.name}>{v.name} ({v.lang})</option>
                    ))}
                  </select>
                </label>
              )}
              {canSpeak && (
                <label>
                  <input id="read-aloud" type="checkbox" checked={readAloud} onChange={(e) => toggleReadAloud(e.target.checked)} /> Read
                  answers aloud to voice questions
                </label>
              )}
              <span className="muted small">Voice is turned into text by Groq. Recordings aren't stored.</span>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
