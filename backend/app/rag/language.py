"""Which language a question is in, with plain rules (no LLM call, so it is instant and free).

Three cases matter here:
  "en"       English
  "hi"       Hindi in Devanagari script (typed, or what speech-to-text returns for spoken Hindi)
  "hinglish" Hindi written in English letters, e.g. "mujhe account kholne ke liye kya chahiye"

Devanagari is unmistakable. Hinglish is recognised by common Hindi words that are not English
words; at least two of them are needed, so a stray "hai" in an English sentence does not count.
The search side of the app is English, so non-English questions are translated for searching and
the checked answer is translated back (see graph.py).
"""

import re

_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")

# Hindi words that are not English words, as people type them in English letters.
_HINGLISH = frozenset("""
kya hai hain kaise kaisa kaisi mujhe mera meri mere chahiye nahi nahin kitna kitne kitni kab kahan
kaun kyun kyon karna karne karni karu karun liye aap apna apni khata paisa paise batao bataiye bataye
samjhao samjhaiye wala wali abhi bhi aur lekin agar hota hoti hoga hogi sakta sakti sakte kholna
kholne jaankari jankari kripya dhanyavad shukriya namaste namaskar kaisey hoon hun tha thi
""".split())


def normalize_digits(text: str) -> str:
    """Devanagari digits become ASCII digits, so a number typed as १२३४ is still caught by the
    personal-data masking and read correctly by the search."""
    return text.translate(_DEVANAGARI_DIGITS)


def detect_language(text: str, hint: str | None = None) -> str:
    """"en", "hi" or "hinglish". hint is the language speech-to-text reported ("hi" or "en"):
    a Hindi voice question is always answered in Hindi, whichever script the transcript uses."""
    if _DEVANAGARI.search(text) or hint == "hi":
        return "hi"
    words = re.findall(r"[a-z']+", text.lower())
    if sum(1 for w in words if w in _HINGLISH) >= 2:
        return "hinglish"
    return "en"


LANGUAGE_NAMES = {"hi": "Hindi (Devanagari script)", "hinglish": "Hinglish (Hindi written in English letters)"}
