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

// Browsers don't say whether a voice is female, so these are the well-known female voices by name.
const FEMALE = /(?<![a-z])(female|woman|swara|neerja|heera|kalpana|lekha|veena|samantha|karen|moira|tessa|zira|aditi|raveena|priya|google (?:हिन्दी|hindi)|google us english)/i;
const MALE = /(?<!fe)male|(?<![a-z])(ravi|hemant|madhur|prabhat|rishi|james|daniel|david|mark|alex|fred|rocko)(?![a-z])/i;

function pickVoice(voices, lang, preferredName) {
  const base = lang.slice(0, 2);
  const matching = voices.filter((v) => v.lang.toLowerCase().startsWith(base));
  const chosen = preferredName && matching.find((v) => v.name === preferredName);
  if (chosen) return chosen;
  const exact = (v) => v.lang.toLowerCase().replace("_", "-") === lang.toLowerCase();
  const ranked = [
    ...matching.filter((v) => FEMALE.test(v.name) && exact(v)),
    ...matching.filter((v) => FEMALE.test(v.name)),
    ...matching.filter((v) => !MALE.test(v.name) && exact(v)),
    ...matching.filter((v) => !MALE.test(v.name)),
    ...matching,
  ];
  return ranked[0] || null;
}

// The English and Hindi voices this device has, for the voice picker.
export async function availableVoices() {
  if (!speechSupported()) return [];
  const voices = await voicesReady();
  return voices
    .filter((v) => /^(en|hi)/i.test(v.lang))
    .map((v) => ({ name: v.name, lang: v.lang, female: FEMALE.test(v.name) }))
    .sort((a, b) => Number(b.female) - Number(a.female) || a.name.localeCompare(b.name));
}

// Saying or typing just "stop" should quiet the assistant, not be asked as a question.
const STOP_WORDS = /^\s*(?:please\s+)?(?:stop|stop it|stop talking|quiet|enough|shut up|ruko|ruk jao|ruk jaiye|chup|chup raho|bas|रुको|रुक जाओ|रुकिए|चुप|चुप रहो|बस|बंद करो)\s*[.!?।]*\s*$/i;
export const isStopCommand = (text) => STOP_WORDS.test(text || "");

export function stopSpeaking() {
  if (speechSupported()) window.speechSynthesis.cancel();
}

// Speaks text. Resolves to "spoken", "no-voice" (this device has no voice for the language, so nothing
// is read in a wrong accent) or "stopped".
export async function speak(text, { onStart, onEnd, voiceName } = {}) {
  if (!speechSupported() || !text) return "no-voice";
  const lang = speechLanguage(text);
  const voice = pickVoice(await voicesReady(), lang, voiceName);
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
