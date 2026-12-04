"""Input and output guards for the chat agent."""

import re
from dataclasses import dataclass, field

from app.agent.entities import extract_order_numbers
from app.agent.risk import detect_self_harm
from app.rag.safety import clean_text, scan_for_injection

MAX_MESSAGE_CHARS = 1000

# Card-like digit runs (13-19 digits, optional spaces/dashes), and secrets typed after a label.
_CARD = re.compile(r"\b(?:\d[ -]?){12,18}\d\b")
_LABELLED_SECRET = re.compile(
    r"\b(cvv|cvc|otp|pin|password|passcode)\b(\s*(is|:|=|-)?\s*)\S+", re.IGNORECASE
)
_SECRET_OUTPUT = re.compile(
    r"eyJ[\w-]{10,}\.[\w-]{10,}|password_hash|jwt_secret|secret[_ ]key|BEGIN [A-Z ]*PRIVATE KEY",
    re.IGNORECASE,
)


@dataclass
class InputCheck:
    text: str
    flags: list[str] = field(default_factory=list)


def mask_sensitive(text: str) -> tuple[str, bool]:
    masked = _CARD.sub("[card number removed]", text)
    masked = _LABELLED_SECRET.sub(lambda m: f"{m.group(1)}{m.group(2)}[removed]", masked)
    return masked, masked != text


def check_input(raw: str) -> InputCheck:
    """Clean, truncate and mask before anything is processed or stored."""
    text = clean_text(raw).strip()
    flags: list[str] = []
    if detect_self_harm(text):  # on the full text, before truncation; never model-dependent
        flags.append("self_harm")
    if len(text) > MAX_MESSAGE_CHARS:
        text = text[:MAX_MESSAGE_CHARS]
        flags.append("truncated")
    text, masked = mask_sensitive(text)
    if masked:
        flags.append("sensitive_data_masked")
    scan = scan_for_injection(text)
    if scan.flagged:
        # Not refused: permissions are enforced in code, so injection can only change wording.
        # The flag is audited and keeps the LLM out of this turn's classification.
        flags.append("injection_suspected")
    return InputCheck(text, flags)


SAFE_FALLBACK = (
    "Sorry, I couldn't put together a safe answer to that. "
    "I can connect you with a support agent if you'd like."
)


def check_output(reply: str, allowed_order_numbers: set[str]) -> tuple[str, list[str]]:
    """Last line of defence before a reply leaves the server."""
    problems: list[str] = []
    foreign = set(extract_order_numbers(reply)) - allowed_order_numbers
    if foreign:
        problems.append("foreign_order_number")
    if _SECRET_OUTPUT.search(reply):
        problems.append("secret_like_content")
    if _CARD.search(reply):
        problems.append("card_like_number")
    if problems:
        return SAFE_FALLBACK, problems
    return reply, problems
