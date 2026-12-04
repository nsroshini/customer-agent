"""Deterministic extraction of order numbers, refund reasons and product search terms."""

import re

from app.services.eligibility import RefundReason

_ORDER = re.compile(r"\bord[-\s]?(\d{5,10})\b", re.IGNORECASE)

_REASONS: list[tuple[RefundReason, re.Pattern[str]]] = [
    (
        RefundReason.WRONG_ITEM,
        re.compile(
            r"\b(wrong (item|product|colou?r|one)|not what i ordered|different (item|product))"
        ),
    ),
    (
        RefundReason.DAMAGED_IN_TRANSIT,
        re.compile(
            r"\b(damaged|crushed|smashed|broken (box|package|parcel)|dent\w*|torn|cracked|"
            r"arrived broken|came broken)"
        ),
    ),
    (
        RefundReason.DEFECTIVE,
        re.compile(
            r"\b(defect\w*|faulty|not working|doesn'?t work|stopped working|"
            r"won'?t (turn|switch) on|broken|dead|"
            # follow-up to the remediation pass: common fault descriptions
            r"leak\w*|overheat\w*|malfunction\w*|short[- ]circuit\w*|sparks?|sparking|"
            r"(keeps?|kept) (disconnecting|switching off|turning off|restarting|crashing)|"
            r"(won'?t|doesn'?t|does not|will not|stopped) (charge|charging|pair|pairing|heat|"
            r"heating|connect|connecting|power on))"
        ),
    ),
    (
        RefundReason.WRONG_SIZE,
        re.compile(r"\b(size|too (small|big|large|tight|loose)|doesn'?t fit|does not fit)"),
    ),
    (
        RefundReason.CHANGED_MIND,
        re.compile(
            r"\b(changed my mind|don'?t (want|need|like)|no longer (want|need)|not needed|"
            r"didn'?t like)"
        ),
    ),
]

_PRODUCT_STOPWORDS = frozenset(
    "a an the is are do does you have sell stock in of for on to what whats what's how much "
    "price cost costs tell me about any your there it its this that please can i get show "
    "available availability details info information specs features warranty back still "
    "which and or with buy want need looking".split()
)
_WORD = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def extract_order_numbers(text: str) -> list[str]:
    seen: list[str] = []
    for digits in _ORDER.findall(text):
        number = f"ORD-{digits}"
        if number not in seen:
            seen.append(number)
    return seen


def extract_reason(text: str) -> RefundReason | None:
    lowered = text.lower()
    for reason, pattern in _REASONS:
        if pattern.search(lowered):
            return reason
    return None


def product_terms(text: str) -> list[str]:
    """Search words for product_lookup, longest first (most specific)."""
    words = [w for w in _WORD.findall(text.lower()) if w not in _PRODUCT_STOPWORDS and len(w) >= 3]
    return sorted(dict.fromkeys(words), key=len, reverse=True)[:4]
