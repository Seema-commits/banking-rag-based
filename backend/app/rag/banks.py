"""Banks named in questions and bank tags on documents.

The assistant is a general banking guide. Most documents are general guidance that applies to
every bank in India (RBI rules); some belong to one particular bank and carry a bank tag. When a
question names a bank, the agent checks whether any document carries that tag: if so it answers
from those documents and cites them, if not it says plainly that it has nothing specific for that
bank. Recognising a name uses a fixed list rather than an LLM call: it is instant, free and
predictable, and extra names can be added with EXTRA_BANK_NAMES.
"""

import re
from functools import lru_cache

# Display name -> other ways people write it. Matched as whole words, ignoring case.
KNOWN_BANKS: dict[str, list[str]] = {
    "HDFC Bank": ["hdfc"],
    "ICICI Bank": ["icici"],
    "State Bank of India": ["sbi", "state bank of india", "state bank"],
    "Axis Bank": ["axis bank"],
    "Kotak Mahindra Bank": ["kotak"],
    "Punjab National Bank": ["pnb", "punjab national bank"],
    "Bank of Baroda": ["bank of baroda"],
    "Canara Bank": ["canara"],
    "Union Bank of India": ["union bank"],
    "Bank of India": ["bank of india"],
    "Indian Bank": ["indian bank"],
    "Indian Overseas Bank": ["indian overseas bank", "iob"],
    "Central Bank of India": ["central bank of india"],
    "UCO Bank": ["uco bank"],
    "Bank of Maharashtra": ["bank of maharashtra"],
    "IDFC FIRST Bank": ["idfc"],
    "IDBI Bank": ["idbi"],
    "Yes Bank": ["yes bank"],
    "IndusInd Bank": ["indusind"],
    "Federal Bank": ["federal bank"],
    "RBL Bank": ["rbl"],
    "South Indian Bank": ["south indian bank"],
    "Karur Vysya Bank": ["karur vysya", "kvb"],
    "Bandhan Bank": ["bandhan"],
    "AU Small Finance Bank": ["au small finance", "au bank"],
    "Equitas Small Finance Bank": ["equitas"],
    "Ujjivan Small Finance Bank": ["ujjivan"],
    "Airtel Payments Bank": ["airtel payments bank"],
    "India Post Payments Bank": ["india post payments bank", "ippb"],
    "Paytm Payments Bank": ["paytm payments bank"],
    "Fino Payments Bank": ["fino"],
    "Jio Payments Bank": ["jio payments bank"],
    "Citibank": ["citibank", "citi bank"],
    "HSBC": ["hsbc"],
    "Standard Chartered": ["standard chartered"],
    "DBS Bank": ["dbs"],
    "Deutsche Bank": ["deutsche bank"],
    "Barclays": ["barclays"],
}


# Regulators and institutions whose names contain a bank's name ("Reserve Bank of India" contains
# "Bank of India"). They're about rules every bank follows, so they're blanked out before matching.
NOT_BANKS = re.compile(r"reserve\s+bank(?:\s+of\s+india)?|world\s+bank|national\s+housing\s+bank|nabard",
                       re.IGNORECASE)


def _aliases(extra: tuple[str, ...]) -> dict[str, set[str]]:
    banks = {display: {display.lower(), *aliases} for display, aliases in KNOWN_BANKS.items()}
    for name in extra:
        name = name.strip()
        if name:
            banks.setdefault(name, {name.lower()})
    return banks


@lru_cache(maxsize=8)
def _patterns(extra: tuple[str, ...]) -> list[tuple[str, re.Pattern]]:
    result = []
    for display, names in _aliases(extra).items():
        # Longest first, so "bank of india" isn't cut short by a shorter alias.
        alternatives = "|".join(re.escape(a) for a in sorted(names, key=len, reverse=True))
        result.append((display, re.compile(rf"(?<![\w-])(?:{alternatives})(?![\w-])", re.IGNORECASE)))
    return result


def find_banks(text: str, extra_names: list[str] | tuple[str, ...] = ()) -> list[str]:
    """Display names of every bank named in the text, in the order they appear."""
    if not text:
        return []
    text = NOT_BANKS.sub(lambda m: " " * len(m.group()), text)
    spans: list[tuple[int, int, str]] = []
    for display, pattern in _patterns(tuple(extra_names)):
        for match in pattern.finditer(text):
            spans.append((match.start(), match.end(), display))
    # "State Bank of India" also contains "Bank of India": keep the longest name at each place.
    spans.sort(key=lambda s: (s[0], -(s[1] - s[0])))
    kept: list[tuple[int, int, str]] = []
    for start, end, display in spans:
        if any(k[0] <= start and end <= k[1] for k in kept):
            continue
        kept.append((start, end, display))
    found: list[str] = []
    for _, _, display in kept:
        if display not in found:
            found.append(display)
    return found


def canonical_bank(name: str, extra_names: list[str] | tuple[str, ...] = ()) -> str:
    """The standard display name for a bank tag typed by an admin ("sbi" -> "State Bank of India").
    Unknown names are kept, tidied up. An empty tag means the document is general guidance."""
    name = " ".join((name or "").split())
    if not name:
        return ""
    lowered = name.lower()
    for display, names in _aliases(tuple(extra_names)).items():
        if lowered in names:
            return display
    return name if any(c.isupper() for c in name) else name.title()


def join_names(names: list[str]) -> str:
    """"SBI", "SBI and HDFC Bank", "SBI, HDFC Bank and ICICI Bank"."""
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]
