// Empty in dev (Vite proxies /api). Set VITE_API_URL for a separately hosted backend.
const BASE = import.meta.env.VITE_API_URL ?? "";

async function request(path, { adminKey, headers, ...options } = {}) {
  const res = await fetch(`${BASE}${path}`, {
    ...options,
    headers: {
      ...(adminKey ? { "X-Admin-Key": adminKey } : {}),
      ...headers,
    },
  });
  if (!res.ok) {
    let message = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      if (typeof body.detail === "string") message = body.detail;
    } catch {
      /* non-JSON error body */
    }
    const err = new Error(message);
    err.status = res.status;
    throw err;
  }
  return res.status === 204 ? null : res.json();
}

export const api = {
  // History is kept on the server; the client only sends the session id it got back.
  chat: (question, sessionId) =>
    request("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, session_id: sessionId }),
    }),

  suggestions: () => request("/api/suggestions"),

  // Same as chat(), but calls onStep(stepName) as each agent step starts and onToken(text) while
  // the answer is being written (a draft; the resolved result holds the final, checked answer).
  // options: { voice: true, language: "en" | "hi" } for a spoken question (language is what was heard).
  chatStream: async (question, sessionId, onStep, onToken, options = {}) => {
    const res = await fetch(`${BASE}/api/chat/stream`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        question,
        session_id: sessionId,
        input_mode: options.voice ? "voice" : "text",
        language: options.language || null,
      }),
    });
    if (!res.ok || !res.body) {
      let message = `Request failed (${res.status})`;
      try {
        const body = await res.json();
        if (typeof body.detail === "string") message = body.detail;
      } catch {
        /* non-JSON error body */
      }
      throw new Error(message);
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let end;
      while ((end = buffer.indexOf("\n\n")) >= 0) {
        const line = buffer.slice(0, end).replace(/^data: /, "");
        buffer = buffer.slice(end + 2);
        const event = JSON.parse(line);
        if (event.type === "step") onStep?.(event.step);
        else if (event.type === "token") onToken?.(event.text);
        else if (event.type === "result") return event;
        else if (event.type === "error") throw new Error(event.detail || "Request failed");
      }
    }
    throw new Error("The connection closed before the answer arrived. Please try again.");
  },

  // Turns a recording into text: { text, language: "en" | "hi" }. language "auto" lets the server detect it.
  transcribe: (blob, language = "auto") => {
    const form = new FormData();
    form.append("audio", blob, "question");
    if (language !== "auto") form.append("language", language);
    return request("/api/voice/transcribe", { method: "POST", body: form });
  },

  // A short version of an answer to read aloud: { text, shortened }.
  spokenSummary: (text) =>
    request("/api/voice/summary", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text }),
    }),

  feedback: (messageId, rating, comment) =>
    request("/api/feedback", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message_id: messageId, rating, comment: comment || null }),
    }),

  insights: (adminKey) => request("/api/admin/insights", { adminKey }),

  monitoring: (adminKey, hours, showHidden = false) =>
    request(`/api/admin/monitoring?hours=${hours}${showHidden ? "&show_hidden=true" : ""}`, { adminKey }),

  // Mark records reviewed / excluded from stats, or undo: { ids?, session_id?, reviewed?, excluded?, note? }.
  mark: (adminKey, body) =>
    request("/api/admin/interactions/mark", {
      method: "POST",
      adminKey,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),

  interaction: (adminKey, id) => request(`/api/admin/interactions/${encodeURIComponent(id)}`, { adminKey }),

  clearCache: (adminKey) => request("/api/admin/cache/clear", { method: "POST", adminKey }),

  // Downloads a text file from an admin endpoint (CSV / JSONL).
  download: async (adminKey, path, filename) => {
    const res = await fetch(`${BASE}${path}`, { headers: { "X-Admin-Key": adminKey } });
    if (!res.ok) throw new Error(`Download failed (${res.status})`);
    const url = URL.createObjectURL(await res.blob());
    Object.assign(document.createElement("a"), { href: url, download: filename }).click();
    URL.revokeObjectURL(url);
  },

  // Returns the JSONL text of unanswered/downvoted questions for the eval set.
  evalCandidates: async (adminKey) => {
    const res = await fetch(`${BASE}/api/admin/insights/eval-candidates`, {
      headers: { "X-Admin-Key": adminKey },
    });
    if (!res.ok) throw new Error(`Export failed (${res.status})`);
    return res.text();
  },

  verifyAdmin: (adminKey) => request("/api/admin/verify", { adminKey }),

  listDocuments: (adminKey) => request("/api/admin/documents", { adminKey }),

  // tags: { bank, source_url, doc_date } apply to every file in this upload (bank empty = general guidance).
  uploadDocuments: (adminKey, files, tags = {}) => {
    const form = new FormData();
    for (const f of files) form.append("files", f);
    for (const [k, v] of Object.entries(tags)) if (v) form.append(k, v);
    return request("/api/admin/documents", { method: "POST", body: form, adminKey });
  },

  deleteDocument: (adminKey, id) =>
    request(`/api/admin/documents/${encodeURIComponent(id)}`, {
      method: "DELETE",
      adminKey,
    }),
};
