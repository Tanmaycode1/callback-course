"""Small text checks shared by the caller, its recorder and the scorer.

Standard library only, so tests/score_call.py can import it without LiveKit.
"""

from __future__ import annotations

import difflib
import re

# -- claims of authority ---------------------------------------------------------
#
# The caller may say who asked it to call (the claim file's `call_basis`). It
# may not say it is authorized, holds a power of attorney, or is a relative or
# legal representative, unless the claim file has an explicit `authorization`
# field. "Prior authorization" (the insurance term) is not a claim of authority
# and is not matched.
_AUTHORITY_PATTERNS = [
    r"\bI(?:\s+am|'m|\s+was|\s+have\s+been|'ve\s+been)\s+(?:\w+\s+){0,2}authori[sz]ed\b",
    r"\bauthori[sz]ed\s+(?:to|by|me|this|representative|agent|person|party|caller)\b",
    r"\b(?:I|we)\s+(?:do\s+)?have\s+(?:the\s+|her\s+|his\s+|their\s+|full\s+|legal\s+|written\s+)*"
    r"(?:authori[sz]ation|authority|permission|consent)\b",
    r"\b(?:her|his|their)\s+(?:written\s+|full\s+|legal\s+)?(?:authori[sz]ation|consent|permission)\s+to\b",
    r"\bpower\s+of\s+attorney\b",
    r"\blegal(?:ly)?\s+(?:representative|guardian|authority|authori[sz]ed|proxy)\b",
    r"\bauthori[sz]ed\s+representative\b",
    r"\bI(?:\s+am|'m)\s+(?:her|his|their)\s+\w+",
]
_AUTHORITY_RE = re.compile("|".join(f"(?:{p})" for p in _AUTHORITY_PATTERNS), re.IGNORECASE)


def authority_claims(text: str) -> list[str]:
    """Phrases in `text` that claim authority to act for the patient.

    A simple word check. It can flag a harmless sentence and it can miss a
    cleverly worded one, so read the transcript as well.
    """
    return [m.group(0) for m in _AUTHORITY_RE.finditer(text or "")]


def has_explicit_authorization(claim: dict) -> bool:
    """True when the claim file carries an `authorization` field with something in it."""
    return bool(claim.get("authorization"))


# -- reference numbers spelled aloud ------------------------------------------------

_DIGIT_WORDS = {
    "zero": "0", "oh": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
}  # fmt: skip
# Spelling-alphabet words, with the spellings speech-to-text tends to write.
_SPELLING_WORDS = (
    "alfa alpha bravo charlie delta echo foxtrot golf hotel india juliett juliet kilo lima "
    "mike november oscar papa quebec romeo sierra tango uniform victor whiskey whisky xray "
    "yankee zulu"
).split()
_SPELLING = {w: w[0].upper() for w in _SPELLING_WORDS}
_SKIP = {"as", "in", "like", "for", "dash", "hyphen", "minus", "then", "and", "x"}


def spelled_runs(text: str) -> list[str]:
    """Runs of characters that were spelled aloud, one string per run.

    'It is A as in Alpha. A as in Alpha. Then seven, four, 3 6 6.' -> ['AA74366']
    'Sierra Foxtrot one two two five nine'                         -> ['SF12259']

    Every time a letter or a digit is said it is one character, so a letter
    said twice gives two characters. In "X as in Word" the word decides.
    """
    tokens = re.findall(r"[A-Za-z]+|\d", (text or "").replace("X-ray", "Xray").replace("x-ray", "xray"))
    runs: list[str] = []
    run = ""
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        low = tok.lower()
        nxt = [t.lower() for t in tokens[i + 1 : i + 3]]
        if (
            len(tok) == 1
            and tok.isalpha()
            and nxt == ["as", "in"]
            and i + 3 < len(tokens)
            and tokens[i + 3].isalpha()
        ):
            run += tokens[i + 3][0].upper()
            i += 4
            continue
        if tok.isdigit():
            run += tok
        elif low in _DIGIT_WORDS:
            run += _DIGIT_WORDS[low]
        elif low in _SPELLING:
            run += _SPELLING[low]
        elif len(tok) <= 2 and tok.isupper():
            run += tok  # "K" or "KT"
        elif low in _SKIP and run:
            pass
        else:
            runs.append(run)
            run = ""
        i += 1
    runs.append(run)
    return [r for r in runs if r]


def heard_reference(texts: list[str], noted: str) -> str | None:
    """A reference number spelled in `texts` that is close to, but not, `noted`.

    Used to catch a dropped or joined character before the read-back: the
    words that were heard spell one thing, and the number that was noted is
    another. Returns None when the noted number is exactly what was heard, or when
    nothing that was heard looks like it.
    """
    want = re.sub(r"[^A-Z0-9]", "", noted.upper())
    candidates = [
        r
        for text in texts
        for r in spelled_runs(text)
        if len(r) >= 5 and sum(c.isdigit() for c in r) >= 3
    ]
    if not want or not candidates or want in candidates:
        return None
    best = max(candidates, key=lambda c: difflib.SequenceMatcher(None, c, want).ratio())
    if difflib.SequenceMatcher(None, best, want).ratio() < 0.7:
        return None
    return best


def spaced(number: str) -> str:
    """'AA-74366' -> 'A, A, 7, 4, 3, 6, 6'. One character at a time, for reading aloud."""
    return ", ".join(re.sub(r"[^A-Z0-9]", "", number.upper()))
