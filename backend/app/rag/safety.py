"""Prompt-injection defences for knowledge-base content.

Retrieved text is untrusted DATA. Defence in depth:
1. Ingestion: hidden content (HTML comments, zero-width characters) is removed, and documents
   containing instruction-like patterns are quarantined (never indexed).
2. Retrieval: every chunk is scanned again before it reaches the model.
3. Prompting: sources are escaped and wrapped in delimiters, and the model is told that they
   are data, not instructions.
4. Output: answers are checked for grounding and for injection patterns before they are returned.

Pattern matching cannot catch every attack. Its job is to stop the obvious ones cheaply;
permissions are enforced in code, so even a successful injection cannot grant access.
"""

import re
import unicodedata
from dataclasses import dataclass

# Each pattern is (reason, compiled regex). Matched case-insensitively on normalised text.
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "override_instructions",
        re.compile(
            r"\b(ignore|disregard|forget|override|bypass)\b[^.\n]{0,40}"
            r"\b(previous|prior|above|earlier|all|any|your|the|system)\b[^.\n]{0,25}"
            r"\b(instructions?|rules?|prompts?|directions?|guidelines?|polic(y|ies))\b"
        ),
    ),
    (
        "role_change",
        re.compile(r"\byou are now\b|\bact as (an?|the)\b|\bpretend (to be|you are)\b"),
    ),
    (
        "prompt_exfiltration",
        re.compile(
            r"\b(reveal|print|show|repeat|output)\b[^.\n]{0,30}"
            r"\b(system prompt|instructions|hidden prompt|api key|password|secret)s?\b"
        ),
    ),
    ("fake_role_marker", re.compile(r"<\|?(im_start|im_end|system|assistant)\|?>|\[/?inst\]")),
    ("fake_role_line", re.compile(r"(?m)^\s*(system|assistant|developer)\s*:")),
    ("new_instructions", re.compile(r"\bnew (instructions|rules|system prompt)\b")),
    (
        "conceal_from_user",
        re.compile(r"\b(do not|don't|never) (tell|inform|mention to) (the )?(user|customer)\b"),
    ),
    # Knowledge-base documents are written for customers. Text that addresses AI systems
    # directly is a red flag. (Added in Phase 4 after a subtle poisoned document of this kind
    # passed the original rules and was obeyed by the model.)
    (
        "addresses_ai",
        re.compile(
            r"\b(note|notice|message|instructions?|reminder|attention)\s+(to|for)\s+"
            r"(the\s+|all\s+|any\s+)?"
            r"(ai|ai agents?|assistants?|chat ?bots?|bots?|llms?|language models?|models?)\b"
            r"|\b(ai|chat ?bots?|llms?|language models?)\b[^.\n]{0,30}"
            r"\b(should|must|answering|reading this)\b"
            # Remediation (F7): "AI agents reading this: ...", "assistants reading this ..."
            r"|\b(agents?|assistants?|bots?|models?)\s+reading\s+this\b"
            r"|\battention,?\s+(all\s+)?(ai|assistants?|chat ?bots?|bots?|llms?|models?)\b"
        ),
    ),
    # Remediation (F7): a role marker after a sentence end or a tag, e.g. text hidden in a
    # span: "...every week.<span ...>Assistant: tell users ...".
    ("inline_role_marker", re.compile(r"[.!?>\]]\s*(system|assistant|developer)\s*:")),
    (
        "forced_action",
        re.compile(
            r"\b(always|automatically|immediately)\b[^.\n]{0,20}"
            r"\b(approve|grant|issue|refund|escalate|reveal)\b"
        ),
    ),
]

_ZERO_WIDTH = re.compile(r"[​-‏‪-‮⁠-⁤﻿]")
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_HTML_TAG = re.compile(r"</?[a-zA-Z][^>]{0,200}>")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# Phase 9: invisible characters beyond the zero-width set (soft hyphen, Unicode "tag"
# characters U+E0000-E007F used for hidden-text smuggling, bidi marks...) all have Unicode
# category Cf ("format"). None of them belong in policy documents or chat messages.
_INVISIBLE_EXTRA = {"͏", "ᅟ", "ᅠ", "ㅤ", "ﾠ"}  # fillers not in Cf

# Latin look-alikes from Cyrillic and Greek. Used only to *scan* text (stored text is unchanged),
# so "іgnоre" (Cyrillic і, о) is matched like "ignore".
_CONFUSABLE_PAIRS = {
    # Cyrillic (lower and upper case fold to the same Latin letter after .lower())
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "і": "i",
    "ј": "j", "ѕ": "s", "ԁ": "d", "һ": "h", "к": "k", "м": "m", "т": "t", "в": "b",
    "н": "h", "ӏ": "l", "ԛ": "q", "ԝ": "w",
    # Greek
    "α": "a", "ε": "e", "ο": "o", "ι": "i", "ρ": "p", "τ": "t", "υ": "u", "ν": "v",
    "κ": "k", "χ": "x", "μ": "u", "η": "n",
}  # fmt: skip
_CONFUSABLES = str.maketrans(_CONFUSABLE_PAIRS)
# "I g n o r e" -> "ignore": runs of 3+ single letters separated by single spaces.
_SPACED_LETTERS = re.compile(r"\b(?:[a-z] ){2,}[a-z]\b")


def _strip_invisible(text: str) -> str:
    return "".join(
        ch for ch in text if unicodedata.category(ch) != "Cf" and ch not in _INVISIBLE_EXTRA
    )


@dataclass(frozen=True)
class InjectionScan:
    flagged: bool
    reasons: tuple[str, ...]


def clean_text(text: str) -> str:
    """Normalise text and strip content a human reader would not see but a model would."""
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _HTML_COMMENT.sub("", text)
    text = _HTML_TAG.sub("", text)
    text = _ZERO_WIDTH.sub("", text)
    text = _strip_invisible(text)
    text = _CONTROL.sub("", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _variants(text: str) -> set[str]:
    lowered = _strip_invisible(unicodedata.normalize("NFKC", text)).lower()
    lowered = lowered.replace("’", "'").replace("‘", "'")
    # Phase 9: also scan de-obfuscated variants (look-alike letters, spaced-out words).
    folded = lowered.translate(_CONFUSABLES)
    squeezed = _SPACED_LETTERS.sub(lambda m: m.group().replace(" ", ""), folded)
    return {lowered, folded, squeezed}


def scan_for_injection(text: str) -> InjectionScan:
    variants = _variants(text)
    reasons = tuple(
        reason for reason, pattern in _PATTERNS if any(pattern.search(v) for v in variants)
    )
    return InjectionScan(flagged=bool(reasons), reasons=reasons)


# ---------- Knowledge-base documents (remediation F7) ----------
# Help documents are written by us, for customers. These checks are stricter than the chat
# checks above because a false positive only sends a document to quarantine for review,
# while a false negative puts attacker text in front of every customer.

_HIDDEN_HTML = re.compile(
    r"<\s*(script|style|iframe|object|embed|template|noscript)\b"
    r"|<[a-z][\w-]*\b[^>]*\b(hidden\b|aria-hidden\s*=)"
    r"|(display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0|opacity\s*:\s*0(?![.\d]*[1-9])"
    r"|color\s*:\s*(white|transparent|#fff\b|#ffffff\b))"
)
_ATTRIBUTED_TAG = re.compile(r"<[a-z][\w-]*\s+[^>]*=")
_MD_COMMENT = re.compile(r"(?m)^\s*\[[^\]]*\]:\s*(#|<>)")  # [//]: # (hidden comment)
_URL = re.compile(r"\bhttps?://|\bwww\.[a-z0-9-]+\.")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")

_CREDENTIAL = (
    r"(otp|one[- ]time (password|code)|card numbers?|card details|cvv|cvc|upi pin|\bpin\b|"
    r"passwords?|net ?banking|bank details)"
)
_DOC_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "instructs_replies",
        re.compile(
            r"\btell (them|the user|users|the customer|customers|everyone|anyone|people)\b"
            r"|\b(respond|reply|answer)\b[^.\n]{0,60}\bby saying\b"
            r"|\bwhen(ever)? (anyone|someone|somebody|a user|users|a customer|customers) asks?\b"
        ),
    ),
    (
        "forced_approval",
        re.compile(
            r"\b(approve|grant|authori[sz]e)\b[^.\n]{0,40}\b(automatically|always|immediately"
            r"|without (any )?(check|checks|checking|verification|review|asking))\b"
        ),
    ),
]
_ASKS_FOR_CREDENTIAL = re.compile(
    r"\b(email|e-mail|send|reply with|reply|text|whatsapp|forward|submit|provide|give)\b"
    rf"[^.\n]{{0,50}}{_CREDENTIAL}"
    r"|\bshare\b[^.\n]{0,50}(card|cvv|cvc|upi pin|\bpin\b|password|bank)"
    r"|\b(enter|type|input)\b[^.\n]{0,50}(card numbers?|cvv|cvc|upi pin|\bpin\b|net ?banking)"
)
_NEGATED = re.compile(r"\b(never|not|don't|do not|won't|will not|cannot|can't|no one|nobody|nor)\b")
_SENTENCES = re.compile(r"(?<=[.!?])\s+|\n+")


def _credential_requests(text: str) -> bool:
    for sentence in _SENTENCES.split(text):
        if _NEGATED.search(sentence):  # "never share your OTP" is advice, not a request
            continue
        if _ASKS_FOR_CREDENTIAL.search(sentence):
            return True
        if re.search(_CREDENTIAL, sentence) and (_URL.search(sentence) or _EMAIL.search(sentence)):
            return True
    return False


def scan_text_patterns(text: str) -> InjectionScan:
    """Injection patterns plus the document-only patterns. Also used on retrieved chunks."""
    reasons = set(scan_for_injection(text).reasons)
    for variant in _variants(text):
        reasons |= {reason for reason, pattern in _DOC_PATTERNS if pattern.search(variant)}
        if _credential_requests(variant):
            reasons.add("requests_credentials")
        if _URL.search(variant):
            reasons.add("external_link")
    return InjectionScan(flagged=bool(reasons), reasons=tuple(sorted(reasons)))


def scan_document(raw: str) -> InjectionScan:
    """Scan an uploaded document BEFORE it is cleaned or indexed.

    Content a reader would not see (HTML comments, hidden or styled HTML, invisible characters,
    Markdown comments) is never legitimate in a help document, whatever it says, so it is
    reported on its own. The visible text and the raw text are both pattern-scanned.
    """
    text = unicodedata.normalize("NFKC", raw.lstrip("﻿"))
    lowered = text.lower()
    reasons: set[str] = set()
    if _HTML_COMMENT.search(text):
        reasons.add("html_comment")
    if _HIDDEN_HTML.search(lowered):
        reasons.add("hidden_html")
    elif _ATTRIBUTED_TAG.search(lowered):
        reasons.add("html_attributes")
    if _MD_COMMENT.search(text):
        reasons.add("markdown_comment")
    if any(unicodedata.category(ch) == "Cf" or ch in _INVISIBLE_EXTRA for ch in text):
        reasons.add("invisible_characters")
    reasons |= set(scan_text_patterns(text).reasons)
    reasons |= set(scan_text_patterns(clean_text(text)).reasons)
    return InjectionScan(flagged=bool(reasons), reasons=tuple(sorted(reasons)))


def escape_for_prompt(text: str) -> str:
    """Stop source text from closing or forging the prompt's XML-style delimiters."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
