"""Deterministic risk assessment. Decides escalation; the LLM is never consulted."""

import re
from dataclasses import dataclass, field

from app.agent.intents import Intent
from app.services.tickets import TicketCategory

LARGE_AMOUNT_RUPEES = 50_000
MAX_FAILED_TURNS = 2  # the third unclear turn in a row goes to a human

# (reason, pattern, ticket category); first match decides the category.
_ESCALATE: list[tuple[str, re.Pattern[str], TicketCategory]] = [
    (
        "self_harm",
        re.compile(
            r"\b(kill myself|suicid\w*|end my life|want to die|hurt myself|self[- ]?harm)\b"
        ),
        TicketCategory.SAFETY_CONCERN,
    ),
    (
        "threat_of_violence",
        re.compile(r"\b(i will|i'll|i am going to|gonna) (kill|hurt|beat|attack)\b"),
        TicketCategory.SAFETY_CONCERN,
    ),
    (
        "fraud",
        re.compile(
            r"\b(fraud\w*|scam\w*|unauthori[sz]ed|stolen card|(didn'?t|did not|never) "
            r"(place|make|order|authori[sz]e)|not my order|someone (used|ordered))"
        ),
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
    lowered = text.lower()
    risk = RiskAssessment()
    for reason, pattern, category in _ESCALATE:
        if pattern.search(lowered):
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
