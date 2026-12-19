# Voice, Hindi and Hinglish

## What a user sees

- A **microphone** button next to the text box. Tap it, ask your question, tap **Stop** (it also stops
  by itself after 30 seconds). The words you said appear as your question, and the answer appears with
  its sources and is **read aloud**.
- A **Spoken language** choice: Auto, English or हिन्दी. Auto detects it; choose one if Hindi is
  being misheard.
- A **🔊 button on every answer** to have it read aloud, and a checkbox to turn automatic reading off.
- Questions typed in **Hindi** (Devanagari) or **Hinglish** (Hindi in English letters, for example
  *"mujhe account kholne ke liye kya chahiye"*) are answered in the same language.

## How it works

```
Microphone → recording (browser, ≤ 30 s)
  → POST /api/voice/transcribe → Groq Whisper → text + language heard
  → the text is asked like a typed question (input_mode "voice")
      mask personal data → translate to English if Hindi or Hinglish → cache → hybrid search
      → relevance check → answer → fact-check (on the English answer)
      → translate the checked answer into the user's language → citations
  → shown, and read aloud with the browser's voice
```

- **Why translate?** The embedding model and the documents are English. Translating the question for
  searching, and the checked answer back, keeps the fact-check and the citations exactly as they are for
  English users. English questions skip both translation steps and cost nothing extra.
- **Which language the answer uses:** Devanagari text gets Hindi (Devanagari); Roman-letter Hinglish gets
  Hinglish; a **spoken** Hindi question always gets Hindi, whichever script the transcript used.
  Hinglish is recognised by at least two common Hindi words (kya, hai, kaise, chahiye…); a single
  stray word in an English sentence does not count (`backend/app/rag/language.py`).
- **No English draft for Hindi readers:** English answers stream in as a draft; for Hindi and Hinglish
  the draft would be replaced by the translation, so only the progress steps are shown.
- **The cache holds English answers,** so a Hindi question and its English equivalent share an entry.
- **Greetings, thanks, "who are you?" and "what can you do?"** have fixed replies in English, Hindi and
  Hinglish, with no LLM call.
- Numbers typed in Devanagari digits (२३४५…) are converted before personal-data masking, so an Aadhaar
  number is masked either way.

## Privacy and limits

- Audio is read into memory, sent to Groq for transcription and dropped. It is **never written to disk or
  stored**. Logs record only the size, the language and the number of characters, never the words.
- The transcript is asked like any typed question, so Aadhaar, PAN, card numbers and OTPs are masked
  before search, the LLM, logs and the audit log. The page says that voice is processed by Groq.
- Limits: 30 seconds and `VOICE_MAX_AUDIO_KB` (2 MB) per recording, `VOICE_REQUESTS_PER_MINUTE_PER_IP`
  (6) recordings a minute per visitor, plus the existing daily question cap.
- Voice questions are tagged `channel: "voice"` in the audit log; Monitoring shows a **via voice** count,
  and the two translation steps appear in the time-per-step chart.

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `VOICE_ENABLED` | `true` | `false` switches the endpoint off, for an emergency (the microphone button then shows an error message) |
| `WHISPER_MODEL` | `whisper-large-v3-turbo` | A Groq speech model your key can use (`console.groq.com/docs/models`) |
| `VOICE_MAX_AUDIO_KB` | `2048` | Largest recording accepted |
| `VOICE_REQUESTS_PER_MINUTE_PER_IP` | `6` | Recordings per visitor per minute |

## Cost

Speech-to-text is billed by Groq per hour of audio; check the current rate on `console.groq.com`
and its free-tier limits. For scale, 1,000 ten-second questions is under three hours of audio.
Reading aloud is free (the browser's own voices). Hindi and Hinglish questions add two short
LLM calls (translate in, translate out), a few hundred tokens each.

## Browser notes

- The microphone needs **HTTPS** (Cloud Run has it) or `localhost`, and the user's permission. If it is
  blocked, the page says how to allow it, and typing still works. Browsers without microphone support
  simply don't show the button.
- Chrome and Edge record WebM, Safari records MP4; both are accepted.
- **Reading aloud needs a voice for the language.** Most phones and Chrome on Windows and Mac have a Hindi
  voice; some computers don't. Then the answer stays as text and the page says why. Hinglish and English
  use an Indian English voice.

## Known limits

- Hinglish is understood less reliably than Devanagari Hindi or English, because the translation step has
  to guess the spelling.
- Whisper sometimes hears spoken Hindi as Urdu; the server asks again as Hindi automatically.
- Other languages are declined politely: "I understand English and Hindi."
- Translation adds roughly 2 to 4 seconds to Hindi and Hinglish answers.
- The documents are English; answers in Hindi are translations and should be checked against the
  cited source, like any answer.

## Testing

- Automated: `backend/tests/test_voice.py` (the endpoint, with Groq simulated), `backend/tests/test_hindi.py`
  (detection, masking, translation and caching), `backend/tests/test_smalltalk.py` (Hindi greetings).
- By hand, on the live site: tap the microphone and ask *"How often do I need to do re-KYC?"*, then choose
  हिन्दी and ask *"मुझे re-KYC कितनी बार करना पड़ता है?"*. Check the answer's language, the 🔊 button,
  and Monitoring's **via voice** count.
