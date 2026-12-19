// Reading answers aloud with the browser's own voices (free, nothing is sent anywhere).

export const speechSupported = () => typeof window !== "undefined" && "speechSynthesis" in window;

const DEVANAGARI = /[\u0900-\u097F]/;

// What a person should hear: no citation numbers, links, Markdown symbols or the web-search flag.
export function plainText(markdown) {
  return markdown
    .replace(/<br\s*\/?>/gi, " ")
    .replace(/\[(\d+)\]/g, "")
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
    .replace(/https?:\/\/\S+/g, "")
    .replace(/^\s*\|?[\s:|-]{3,}\|?\s*$/gm, "")
    .replace(/\|/g, ", ")
    .replace(/^\s*(?:[-*•]|\d+\.)\s+/gm, "")
    .replace(/[*_`#>]/g, "")
    .replace(/🌐/g, "")
    .replace(/\s*\n+\s*/g, ". ")
    .replace(/\.\s*\./g, ".")
    .replace(/\s+/g, " ")
    .replace(/\s+([.,;:!?।])/g, "$1")
    .trim();
}

// Hindi text needs a Hindi voice; Hindi written in English letters and English use an Indian English voice.
export const speechLanguage = (text) => (DEVANAGARI.test(text) ? "hi-IN" : "en-IN");

function voicesReady() {
  return new Promise((resolve) => {
    const synth = window.speechSynthesis;
    const have = synth.getVoices();
    if (have.length) return resolve(have);
    const done = () => resolve(synth.getVoices());
    synth.addEventListener("voiceschanged", done, { once: true });
    setTimeout(done, 1000); // some browsers never fire the event
  });
}

function pickVoice(voices, lang) {
  const base = lang.slice(0, 2);
  const matching = voices.filter((v) => v.lang.toLowerCase().startsWith(base));
  return matching.find((v) => v.lang.toLowerCase().replace("_", "-") === lang.toLowerCase()) || matching[0] || null;
}

export function stopSpeaking() {
  if (speechSupported()) window.speechSynthesis.cancel();
}

// Speaks text. Resolves to "spoken", "no-voice" (this device has no voice for the language, so nothing
// is read in a wrong accent) or "stopped".
export async function speak(text, { onStart, onEnd } = {}) {
  if (!speechSupported() || !text) return "no-voice";
  const lang = speechLanguage(text);
  const voice = pickVoice(await voicesReady(), lang);
  if (!voice && lang === "hi-IN") return "no-voice";
  stopSpeaking();
  return new Promise((resolve) => {
    // Long answers are read in sentence-sized pieces: some browsers cut off one long utterance.
    const pieces = text.match(/[^.!?।]+[.!?।]*/g) || [text];
    let i = 0;
    const next = () => {
      if (i >= pieces.length) {
        onEnd?.();
        return resolve("spoken");
      }
      const u = new SpeechSynthesisUtterance(pieces[i++].trim());
      u.lang = voice?.lang || lang;
      if (voice) u.voice = voice;
      u.rate = 0.95;
      if (i === 1) u.onstart = () => onStart?.();
      u.onend = next;
      u.onerror = (e) => {
        onEnd?.();
        resolve(e.error === "canceled" || e.error === "interrupted" ? "stopped" : "no-voice");
      };
      window.speechSynthesis.speak(u);
    };
    next();
  });
}
