"""Deterministic reply templates for tool results.

Tool results are turned into text by code, not by the LLM: amounts, dates and eligibility
decisions are shown exactly as the rules computed them (a 1.7B model rephrasing them could
change a number). The LLM's wording is used only for knowledge-base answers, which pass the
Phase 4 grounding checks.
"""

from datetime import datetime
from typing import Any

HELP_TOPICS = (
    "order status and tracking, returns and refunds, product questions, "
    "our policies (shipping, payments, warranty), or connecting you with a support agent"
)

GREETING = f"Hi! I'm the store's support assistant. I can help with {HELP_TOPICS}."
CLARIFY = (
    f"Sorry, I'm not sure what you need. Could you rephrase it? I can help with {HELP_TOPICS}."
)
OUT_OF_SCOPE = (
    "Sorry, I can only help with questions about your orders and our store. "
    f"For example: {HELP_TOPICS}."
)
DECLINED_OFFER = "No problem. Is there anything else I can help you with?"
EXTRACT_FOLLOW_UP = (
    "If this doesn't answer your question, I can connect you with a support agent. (yes / no)"
)
NO_ORDERS = "I couldn't find any orders on your account."
TICKET_FAILED = (
    "I'm sorry, I couldn't create a support ticket right now. Please try again in a moment."
)
KB_UNAVAILABLE = (
    "I can't reach our help documents right now, so I don't want to guess. "
    "I can connect you with a support agent if you'd like."
)
REASON_QUESTION = (
    "I can check that. What's the reason for the refund for {order}? For example: "
    "changed my mind, wrong size, defective, damaged in transit, or wrong item."
)
SAFETY_MESSAGE = (
    "I'm really sorry you're going through this. You don't have to face it alone. "
    "If you are in India, you can call the Tele-MANAS mental health helpline at 14416 "
    "(free, 24x7). If you are in immediate danger, please call 112."
)
SAFE_FALLBACK_ERROR = (
    "Sorry, something went wrong on our side. Please try again, "
    "or ask me to connect you with a support agent."
)
OFFER_SUFFIX = " Would you like me to create a support ticket for this? (yes / no)"


def _date(value: str | None) -> str | None:
    return datetime.fromisoformat(value).strftime("%d %b %Y") if value else None


def order_list(orders: list[dict[str, Any]], limit: int = 5) -> str:
    lines = [
        f"- {o['order_number']} ({o['status'].replace('_', ' ')}, {o['total']})"
        for o in orders[:limit]
    ]
    return "\n".join(lines)


def ask_order_number(orders: list[dict[str, Any]], *, not_found: str | None = None) -> str:
    start = (
        f"I couldn't find order {not_found} on your account. "
        if not_found
        else "Which order is this about? "
    )
    if not orders:
        return start + NO_ORDERS
    return (
        start
        + "Here are your recent orders:\n"
        + order_list(orders)
        + "\nPlease reply with the order number."
    )


def orders_overview(orders: list[dict[str, Any]]) -> str:
    if not orders:
        return NO_ORDERS
    return "Here are your recent orders:\n" + order_list(orders, limit=10)


def order_status(data: dict[str, Any]) -> tuple[str, bool]:
    """Returns (text, offer_ticket)."""
    d = data["delivery"]
    parts = [f"Order {data['order_number']} is {d['label'].lower()}. {d['explanation']}"]
    est_from, est_to = _date(d["estimated_delivery_from"]), _date(d["estimated_delivery_to"])
    if est_from and est_to and not d["is_delayed"]:
        parts.append(f"Estimated delivery: {est_from} to {est_to}.")
    if d["next_step"]:
        parts.append(d["next_step"])
    as_of = _date(d["as_of"])
    if d["data_source"] == "live":
        parts.append("(Checked with the carrier just now.)")
    else:
        parts.append(
            f"(Based on our stored order record{f' from {as_of}' if as_of else ''}; "
            "live carrier tracking is unavailable right now, so this may be out of date.)"
        )
    offer = bool(d["is_delayed"])
    text = " ".join(parts)
    return (text + OFFER_SUFFIX if offer else text), offer


def return_result(data: dict[str, Any]) -> tuple[str, str | None]:
    """Returns (text, ticket category to offer or None)."""
    order = data["order_number"]
    if data["eligible"]:
        ok = [i["name"] for i in data["items"] if i["returnable"]]
        no = [i["name"] for i in data["items"] if not i["returnable"]]
        text = f"Good news: order {order} can be returned. {data['explanation']}"
        text += f" Returnable: {', '.join(ok)}."
        if no:
            text += f" Not returnable (final sale): {', '.join(no)}."
        text += " Conditions: " + "; ".join(c.lower() for c in data["conditions"]) + "."
        return text + OFFER_SUFFIX, "return_request"
    text = f"Order {order}: {data['explanation']}"
    if data["code"] == "warranty_claim_possible":
        return text + OFFER_SUFFIX, "warranty_claim"
    if data["code"] == "not_delivered_can_cancel":
        return text + " Cancellations are done by a support agent." + OFFER_SUFFIX, "order_issue"
    return text, None


def refund_result(data: dict[str, Any]) -> tuple[str, str | None]:
    order = data["order_number"]
    approval = " I can't approve refunds myself: a support agent reviews every request."
    route = data["route"]
    if route == "return_then_refund":
        text = (
            f"Based on our refund rules, order {order} qualifies for an estimated refund of "
            f"{data['estimated_refund']}. {data['explanation']} The refund goes to your original "
            f"payment method within {data['processing_time']}."
        )
        return text + approval + OFFER_SUFFIX, "refund_request"
    if route == "cancel_order":
        text = (
            f"Order {order} hasn't shipped yet. {data['explanation']} Estimated refund: "
            f"{data['estimated_refund']}, within {data['processing_time']}."
        )
        return text + approval + OFFER_SUFFIX, "order_issue"
    if route == "warranty_claim":
        return f"Order {order}: {data['explanation']}" + OFFER_SUFFIX, "warranty_claim"
    text = (
        f"Order {order} doesn't qualify for a refund under our rules: {data['explanation']} "
        "If you think this is wrong, just ask me to connect you with a support agent."
    )
    return text, None


def cancel_result(data: dict[str, Any]) -> tuple[str, bool]:
    order, status = data["order_number"], data["status"]
    if status in ("pending", "processing"):
        return (
            f"Order {order} hasn't shipped yet, so it can still be cancelled for a full refund. "
            "Cancellations are done by a support agent." + OFFER_SUFFIX,
            True,
        )
    if status == "cancelled":
        return f"Order {order} is already cancelled.", False
    return (
        f"Order {order} has already left our warehouse ({status.replace('_', ' ')}), so it can't "
        "be cancelled. Once it's delivered, you can ask me whether it can be returned.",
        False,
    )


def products(items: list[dict[str, Any]]) -> str:
    lines = []
    for p in items[:3]:
        stock = "in stock" if p["in_stock"] else "currently out of stock"
        warranty = f", {p['warranty_months']}-month warranty" if p["warranty_months"] else ""
        final = ", final sale (not returnable)" if p["final_sale"] else ""
        lines.append(f"- {p['name']} ({p['sku']}): {p['price']}, {stock}{warranty}{final}")
        description = " ".join(str(p.get("description") or "").split())
        if description:  # remediation (F3): usage questions often hinge on the description
            short = description if len(description) <= 160 else description[:157].rstrip() + "..."
            lines.append(f"  {short}")
    return "Here's what I found:\n" + "\n".join(lines)


def ticket_created(data: dict[str, Any]) -> str:
    if not data["created"]:
        return (
            f"You already have an open ticket for this: {data['ticket_number']}. "
            "A support agent will reply there."
        )
    return (
        f"I've created ticket {data['ticket_number']} (priority: {data['priority']}). "
        "A support agent will review it and get back to you."
    )


ESCALATION_INTRO = {
    "self_harm": SAFETY_MESSAGE,
    "threat_of_violence": "I've passed this conversation to our team.",
    "fraud": (
        "I'm sorry about this. I've flagged it as urgent for our team. "
        "Please don't share your password or any OTP with anyone, "
        "and consider changing your password."
    ),
    "account_takeover": (
        "I'm sorry about this. I've flagged it as urgent for our team. "
        "If you can still sign in, please change your password now and don't share any OTP."
    ),
    "chargeback": "I understand. I've passed this payment issue to our team with high priority.",
    "legal_threat": "I understand. I've passed your complaint to our team with high priority.",
    "large_amount": "Because of the amount involved, a support agent needs to handle this.",
    "repeated_failures": "Sorry, I'm having trouble understanding. Let me get a person to help.",
    "human_request": "Sure, I'll connect you with a support agent.",
}
