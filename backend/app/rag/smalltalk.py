"""Friendly replies to greetings, thanks, "who are you?" and "what can you do?" without searching or
an LLM call, in English, Hindi and Hinglish.

Only short messages that are *entirely* small talk match, so "hi, what documents do I need for
KYC?" still goes through the normal pipeline. The replies use the assistant's name and say which
banks have documents of their own, so "which bank are you?" gets a straight answer.
"""

import re
import unicodedata

from app.config import get_settings
from app.rag import registry
from app.rag.banks import join_names
from app.rag.language import detect_language

# Greeting, help and identity replies are followed by clickable example questions in the UI
# (SUGGESTED_QUESTIONS), so the text doesn't list them.
WITH_SUGGESTIONS = {"greeting", "help", "identity"}


def _banks_with_documents() -> list[str]:
    return sorted({d.bank for d in registry.list_documents() if d.bank})


def _replies(lang: str) -> dict[str, str]:
    name = get_settings().assistant_name
    banks = join_names(_banks_with_documents())
    if lang == "hi":
        intro = (f"मैं {name} हूँ, भारत में बैंकिंग के नियमों और दिशानिर्देशों की जानकारी देने वाला सहायक। "
                 "मैं RBI के नियमों और अपने पास मौजूद दस्तावेज़ों के आधार पर, स्रोतों के साथ जवाब देता हूँ। "
                 "मैं कोई बैंक नहीं हूँ और किसी बैंक से जुड़ा नहीं हूँ।")
        scope = (f" मेरे पास {banks} के अपने दस्तावेज़ भी हैं। दूसरे बैंकों के लिए मैं वे सामान्य नियम बता सकता हूँ "
                 "जो सभी बैंकों पर लागू होते हैं।" if banks else
                 " अभी मेरे पास किसी एक बैंक के अलग से दस्तावेज़ नहीं हैं, इसलिए मैं वे सामान्य नियम बताता हूँ "
                 "जो सभी बैंकों पर लागू होते हैं।")
        ask = " इनमें से कोई सवाल चुनें या अपना सवाल लिखें:"
        return {
            "greeting": "नमस्ते! 👋 " + intro + ask,
            "help": intro + scope + ask,
            "identity": intro + scope + " किसी बैंक का नाम लेकर पूछिए, मैं बताऊँगा कि उसके बारे में मेरे पास क्या है।" + ask,
            "thanks": "आपका स्वागत है! क्या मैं और किसी चीज़ में मदद कर सकता हूँ?",
            "goodbye": "अलविदा! बैंकिंग से जुड़ा कोई भी सवाल हो तो कभी भी पूछें।",
        }
    if lang == "hinglish":
        intro = (f"Main {name} hoon, India ke banking rules aur guidelines ki jaankari dene wala assistant. "
                 "Main RBI ke rules aur mere paas maujood documents ke aadhaar par, sources ke saath jawab deta hoon. "
                 "Main koi bank nahi hoon aur kisi bank se juda nahi hoon.")
        scope = (f" Mere paas {banks} ke apne documents bhi hain. Doosre banks ke liye main woh general rules bata "
                 "sakta hoon jo sabhi banks par lagu hote hain." if banks else
                 " Abhi mere paas kisi ek bank ke alag documents nahi hain, isliye main woh general rules batata hoon "
                 "jo sabhi banks par lagu hote hain.")
        ask = " Inme se koi sawal chuniye ya apna sawal likhiye:"
        return {
            "greeting": "Namaste! 👋 " + intro + ask,
            "help": intro + scope + ask,
            "identity": intro + scope + " Kisi bank ka naam lekar poochiye, main bataunga ki uske baare mein mere paas kya hai." + ask,
            "thanks": "Aapka swagat hai! Kya main aur kisi cheez mein madad kar sakta hoon?",
            "goodbye": "Alvida! Banking se juda koi bhi sawal ho toh kabhi bhi poochiye.",
        }
    intro = (f"I'm {name}, an assistant that explains banking rules and guidelines in India, from RBI rules and the "
             "documents I've been given, with sources. I'm not a bank and I'm not affiliated with any bank.")
    scope = (f" I also have documents specific to {banks}. For any other bank I can share the general rules that "
             "apply to all banks." if banks else
             " I don't have any bank-specific documents yet, so I share the general rules that apply to all banks.")
    ask = " Try one of these questions, or type your own:"
    return {
        "greeting": "Hello! 👋 " + intro + ask,
        "help": intro + scope + ask,
        "identity": intro + scope + " Ask about a bank by name and I'll tell you what I have for it." + ask,
        "thanks": "You're welcome! Is there anything else I can help you with?",
        "goodbye": "Goodbye! Come back any time you have a question about banking.",
    }


_FILLER = r"(?:\s+(?:there|again|bot|assistant|team|friend|sir|madam|ma'?am))*"
# (kind, language the wording implies or None to follow the script, pattern for the normalised text)
_PATTERNS = [
    ("greeting", None, rf"(?:hi+|hello+|hey+|hiya|hola|greetings|good\s+(?:morning|afternoon|evening|day)){_FILLER}"
                       r"(?:\s+how\s+are\s+you(?:\s+doing)?)?"),
    ("greeting", None, r"how\s+are\s+you(?:\s+doing)?"),
    ("greeting", "hinglish", r"(?:namaste|namaskar|namaskaar|pranam)(?:\s+ji)?"),
    ("greeting", "hinglish", r"(?:aap|app)\s+kaise\s+(?:hain|hai|ho)|kaise\s+ho"),
    ("greeting", "hi", r"(?:नमस्ते|नमस्कार|हैलो|हेलो|हाय|सुप्रभात|प्रणाम)(?:\s+जी)?"),
    ("greeting", "hi", r"आप\s+कैसे\s+(?:हैं|हो)|कैसे\s+हो"),
    ("thanks", None, r"(?:ok(?:ay)?\s+)?(?:thanks?|thank\s*(?:you|u)|thx|ty|many\s+thanks)"
                     r"(?:\s+(?:so|very)\s+much|\s+a\s+lot)?" + _FILLER),
    ("thanks", "hinglish", r"(?:ok\s+)?(?:dhanyavad|dhanyawad|shukriya|shukria|bahut\s+dhanyavad)(?:\s+ji)?"),
    ("thanks", "hi", r"(?:ठीक\s+है\s+)?(?:धन्यवाद|शुक्रिया|थैंक्स|थैंक\s+यू|बहुत\s+धन्यवाद)(?:\s+जी)?"),
    ("goodbye", None, r"(?:ok(?:ay)?\s+)?(?:bye+|good\s*bye|see\s+you(?:\s+later)?|take\s+care)" + _FILLER),
    ("goodbye", "hinglish", r"alvida|phir\s+milenge|chalta\s+hoon"),
    ("goodbye", "hi", r"अलविदा|फिर\s+मिलेंगे|चलता\s+हूँ|बाय"),
    ("help", None, r"(?:help|what\s+can\s+you\s+do|what\s+do\s+you\s+do|how\s+can\s+you\s+help(?:\s+me)?|"
                   r"what\s+can\s+i\s+ask(?:\s+you)?)"),
    ("help", "hinglish", r"madad|(?:aap|tum)\s+kya\s+kar\s+sakte\s+(?:hain|hai|ho)"),
    ("help", "hi", r"मदद|(?:आप|तुम)\s+क्या\s+कर\s+सकते\s+(?:हैं|हो)"),
    ("identity", None, r"(?:who\s+are\s+you|what(?:\s+is|s|'s)?\s+your\s+name|(?:what|which)\s+bank\s+(?:are\s+you|is\s+this)|"
                       r"are\s+you\s+a\s+bank|(?:your\s+)?bank\s+name|which\s+bank)"),
    ("identity", "hinglish", r"(?:aap|tum)\s+kaun\s+(?:hain|hai|ho)|(?:aapka|apka|tumhara)\s+naam\s+kya\s+(?:hai|hain)|"
                             r"(?:yeh|ye)\s+kaun\s+sa\s+bank\s+hai|kaun\s+sa\s+bank"),
    ("identity", "hi", r"(?:आप|तुम)\s+कौन\s+(?:हैं|हो)|(?:आपका|तुम्हारा)\s+नाम\s+क्या\s+है|"
                       r"(?:यह|ये)\s+कौन\s+सा\s+बैंक\s+है|कौन\s+सा\s+बैंक"),
]
_COMPILED = [(kind, lang, re.compile(rf"^{p}$")) for kind, lang, p in _PATTERNS]


def _normalize(text: str) -> str:
    """Lowercase, drop punctuation and emoji, keep letters, digits, combining marks (Hindi vowel signs)
    and apostrophes."""
    kept = [c if (unicodedata.category(c)[0] in "LNM" or c in "'’") else " " for c in text.lower()]
    return " ".join("".join(kept).replace("’", "'").split())


def small_talk_reply(text: str) -> tuple[str, str] | None:
    """Return (kind, reply) if the whole message is small talk, else None."""
    normalized = _normalize(text)
    if not normalized or len(normalized) > 60:
        return None
    for kind, lang, pattern in _COMPILED:
        if pattern.match(normalized):
            return kind, _replies(lang or detect_language(text))[kind]
    return None
