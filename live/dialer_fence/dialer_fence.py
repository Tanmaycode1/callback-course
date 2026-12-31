"""Allowed-numbers fence for the Callback agent (Part 5, "It goes live").

The agent may phone exactly one place: the made-up insurer. The model never dials. It asks this
module, and this module refuses anything that is not on the allow-list. The check is plain code,
so no wording in a prompt, a letter or a transcript can talk its way past it.

    from dialer_fence import dial, DialRefused
    dial("+1 (415) 555-0142", place_call=telephony.start_call)   # goes through
    dial("+1 900 555 0199", place_call=telephony.start_call)     # raises DialRefused

Numbers are compared in one canonical form: "+" followed by digits only (E.164).
The insurer and its number are invented (555-01xx numbers are reserved for fiction).
"""
from __future__ import annotations

import unicodedata
from typing import Callable

INSURER_NAME = "Brindlemere Health"
ALLOWED_NUMBERS = {
    "+14155550142": f"{INSURER_NAME} claims line (fictional)",
}
DEFAULT_COUNTRY_CODE = "1"
_SEPARATORS = set(" -(). ")


class DialRefused(Exception):
    """Raised instead of dialling. The message is safe to show to the model and to log."""


def normalise(raw: object, default_country_code: str = DEFAULT_COUNTRY_CODE) -> str:
    """Return the number as "+<digits>", or raise DialRefused if it is not a plain phone number.

    Accepted: digits, one leading "+", and the separators space, dash, dot and parentheses.
    A leading "00" is read as "+". Ten digits with no country code get the default country code.
    Everything else is refused, including letters, "tel:" prefixes, commas, semicolons, "#", "*"
    and "x" (those are how extensions and extra dialled digits get smuggled in).
    """
    if not isinstance(raw, str):
        raise DialRefused(f"refused: a phone number must be text, got {type(raw).__name__}")
    text = unicodedata.normalize("NFKC", raw).strip()
    if not text:
        raise DialRefused("refused: empty phone number")
    plus = text.startswith("+")
    body = text[1:] if plus else text
    digits = []
    for ch in body:
        if ch in "0123456789":
            digits.append(ch)
        elif ch in _SEPARATORS:
            continue
        else:
            raise DialRefused(f"refused: character {ch!r} is not allowed in a phone number")
    number = "".join(digits)
    if not plus and number.startswith("00"):
        plus, number = True, number[2:]
    if not plus:
        if len(number) == 10:
            number = default_country_code + number
        elif not (len(number) == 11 and number.startswith(default_country_code)):
            raise DialRefused("refused: number has no country code and is not a 10-digit national number")
    if not 8 <= len(number) <= 15:
        raise DialRefused("refused: a phone number has 8 to 15 digits")
    return "+" + number


def is_allowed(raw: object) -> bool:
    """True only when the number, once normalised, is exactly an allow-list entry."""
    try:
        return normalise(raw) in ALLOWED_NUMBERS
    except DialRefused:
        return False


def check_number(raw: object) -> str:
    """Return the canonical allow-listed number, or raise DialRefused."""
    number = normalise(raw)
    if number not in ALLOWED_NUMBERS:
        raise DialRefused(f"refused: {number} is not on the allowed-numbers list")
    return number


def dial(raw: object, place_call: Callable[[str], object]) -> object:
    """Dial through the fence.

    place_call is the real telephony function. It is called only for an allow-listed number, and
    it receives the canonical form from the allow-list, never the text the model supplied.
    """
    return place_call(check_number(raw))
