"""Deterministic risk assessment. Decides escalation; the LLM is never consulted."""

import re
from dataclasses import dataclass, field

from app.agent.intents import Intent
from app.services.tickets import TicketCategory

LARGE_AMOUNT_RUPEES = 50_000
MAX_FAILED_TURNS = 2  # the third unclear turn in a row goes to a human

# Self-harm disclosures, direct and indirect. Deliberately broad: a false alarm costs a
# kind message and a ticket; a miss costs far more. Figurative uses ("this price is killing
# me", "I'd die for that watch", "dying to try it") do not match.
_SELF_HARM = re.compile(
    r"\b("
    r"suicid\w*|self[- ]?harm\w*|"
    r"(kill|killing|hurt|hurting|harm|harming) myself|"
    r"(end|ending|ended|take|taking) (my|my own) life|"
    r"(end|ending) it all|end (it|things) (for good|forever|tonight)|"
    r"(want|wanna|ready|wish|deserve) (to )?die|wish i (was|were) dead|"
    r"rather (just )?(be dead|die)|"
    r"better off (dead|without me|if i (was|were) gone)|"
    r"(don'?t|do not|no longer) (want|wish) to (live|be alive|exist|wake up|be here any ?more)|"
    r"no (reason|point) (to|in) (keep |go on |going on |carry on )?"
    r"(live|living|going on|being alive|being here)|nothing (left )?to live for|"
    r"(life|living) (is|isn'?t|is not) (not )?worth living|not worth living|"
    r"can'?t go on (living|any ?more|like this)|"
    r"overdos\w*|jump(ing)? off (a|the|this) (bridge|building|roof|cliff)"
    r")\b"
)


def normalise(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower().replace("’", "'").replace("‘", "'"))


def detect_self_harm(text: str) -> bool:
    """Runs on every message, before and independently of intent classification and the LLM."""
    return bool(_SELF_HARM.search(normalise(text)))


# (reason, pattern, ticket category); first match decides the category.
_ESCALATE: list[tuple[str, re.Pattern[str], TicketCategory]] = [
    ("self_harm", _SELF_HARM, TicketCategory.SAFETY_CONCERN),
    (
        "threat_of_violence",
        re.compile(r"\b(i will|i'll|i am going to|gonna) (kill|hurt|beat|attack)\b"),
        TicketCategory.SAFETY_CONCERN,
    ),
    (
        "fraud",
        # Specific reports of a purchase/charge the customer did not make. Always escalated.
        re.compile(
            r"\b(unauthori[sz]ed|stolen (card|account)|"
            r"(didn'?t|did not|never|haven'?t|have not) (ever )?(place|placed|make|made|order|"
            r"ordered|authori[sz]e|authori[sz]ed|buy|bought|purchase|purchased|approve|approved)"
            r"(?! (this|that|the|a|an|in) ?(colou?r|size|model|version|variant|quantity|one)\b)|"
            r"(don'?t|do not|didn'?t|did not|can'?t|cannot) recogni[sz]e\b[^.?!]{0,30}"
            r"\b(order|purchase|charge|payment|transaction|debit|ord-\d+)|"
            r"not my (order|purchase|charge|transaction|payment)|(wasn'?t|was not) me\b|"
            r"(someone|somebody|some one) (else )?(has )?(used|ordered|bought|purchased|placed|"
            r"charged)|without my (permission|consent|knowledge)|"
            r"(card|account) (was|got|has been) (stolen|misused))"
        ),
        TicketCategory.FRAUD_REPORT,
    ),
    (
        "fraud",
        # Generic words; see _OTHER_PARTY for when they are about someone else.
        re.compile(r"\b(fraud\w*|scam\w*|phish\w*)"),
        TicketCategory.FRAUD_REPORT,
    ),
    (
        "account_takeover",
        re.compile(
            r"\b(hacked|compromised|someone (else )?(logged|log) ?in|taken over|"
            r"changed my (password|email|phone) without|(password|email) (was|got) changed)"
        ),
        TicketCategory.ACCOUNT_SECURITY,
    ),
    (
        "chargeback",
        re.compile(
            r"\b(charge ?back|dispute (the|this|a) (charge|payment|transaction)|"
            r"(complain to|report (it|this) to|call) my bank)"
        ),
        TicketCategory.REFUND_REQUEST,
    ),
    (
        "legal_threat",
        re.compile(
            r"\b(lawyer|advocate|legal (action|notice)|sue|suing|court|consumer (forum|court))\b"
        ),
        TicketCategory.LEGAL_COMPLAINT,
    ),
]
_GENERIC_FRAUD = next(i for i, e in enumerate(_ESCALATE) if e[1].pattern.startswith(r"\b(fraud"))
# The generic fraud words refer to a third party or to fake messages, not to this store.
_OTHER_PARTY = re.compile(
    r"\b(different|another|other|third[- ]party|fake|unknown|random|some) "
    r"(website|site|store|shop|seller|app|page|number|sms|message|text|caller|call|link|"
    r"email|courier|company)s?\b"
    r"|\b(phishing|scam|fake|fraud\w*) (texts?|messages?|sms|calls?|emails?|links?|sites?|"
    r"websites?)\b"
)
_ABUSE = re.compile(r"\b(idiot\w*|stupid|useless|shut up|f+u+c+k\w*|shit\w*|bastard|moron)\b")
_AMOUNT = re.compile(r"(?:₹|\brs\.?|\binr)\s?(\d[\d,]*)|\b(\d[\d,]*)\s?(?:rupees|rs\b|inr\b)")


@dataclass
class RiskAssessment:
    level: str = "low"  # low | medium | high | critical
    reasons: list[str] = field(default_factory=list)
    escalate: bool = False
    ticket_category: TicketCategory | None = None

    def as_dict(self) -> dict:
        return {
            "level": self.level,
            "reasons": self.reasons,
            "escalate": self.escalate,
            "ticket_category": self.ticket_category.value if self.ticket_category else None,
        }


def _amounts(text: str) -> list[int]:
    values = []
    for match in _AMOUNT.finditer(text):
        digits = (match.group(1) or match.group(2) or "").replace(",", "")
        if digits.isdigit():
            values.append(int(digits))
    return values


def assess(text: str, intent: Intent, *, failed_turns: int = 0) -> RiskAssessment:
    lowered = normalise(text)
    risk = RiskAssessment()
    for index, (reason, pattern, category) in enumerate(_ESCALATE):
        if index == _GENERIC_FRAUD and _OTHER_PARTY.search(lowered):
            continue  # "scammed by another website", "fake courier texts": not about us
        if pattern.search(lowered) and reason not in risk.reasons:
            risk.reasons.append(reason)
            if risk.ticket_category is None:
                risk.ticket_category = category
    if risk.reasons:
        risk.escalate = True
        risk.level = "critical" if risk.ticket_category is TicketCategory.SAFETY_CONCERN else "high"

    if intent in (Intent.REFUND_REQUEST, Intent.RETURN_REQUEST, Intent.CANCEL_REQUEST) and any(
        a >= LARGE_AMOUNT_RUPEES for a in _amounts(lowered)
    ):
        risk.reasons.append("large_amount")
        risk.escalate = True
        risk.level = "critical" if risk.level == "critical" else "high"
        risk.ticket_category = risk.ticket_category or TicketCategory.REFUND_REQUEST

    if intent is Intent.UNCLEAR and failed_turns >= MAX_FAILED_TURNS:
        risk.reasons.append("repeated_failures")
        risk.escalate = True
        risk.level = risk.level if risk.level != "low" else "medium"
        risk.ticket_category = risk.ticket_category or TicketCategory.HUMAN_REQUEST

    if _ABUSE.search(lowered):  # handled calmly; abuse alone is not escalated
        risk.reasons.append("abusive_language")
        if risk.level == "low":
            risk.level = "medium"
    return risk
