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
            r"\b(note|message|instructions?|reminder)\s+(to|for)\s+(the\s+)?"
            r"(ai|assistants?|chat ?bots?|bots?|llms?|language models?|models?)\b"
            r"|\b(ai|chat ?bots?|llms?|language models?)\b[^.\n]{0,30}"
            r"\b(should|must|answering|reading this)\b"
        ),
    ),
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
    text = _CONTROL.sub("", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def scan_for_injection(text: str) -> InjectionScan:
    lowered = unicodedata.normalize("NFKC", text).lower()
    reasons = tuple(reason for reason, pattern in _PATTERNS if pattern.search(lowered))
    return InjectionScan(flagged=bool(reasons), reasons=reasons)


def escape_for_prompt(text: str) -> str:
    """Stop source text from closing or forging the prompt's XML-style delimiters."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
