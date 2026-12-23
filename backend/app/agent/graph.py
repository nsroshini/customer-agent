"""The support agent as a LangGraph workflow.

    input_guard -> classify_intent -> assess_risk -> route -> <branch> -> output_guard

Who the user is comes from the authenticated request (AgentContext), never from the model.
Every business action goes through app.tools.run_tool (allowlist, validation, ownership
checks, audit). The LLM is used for two things only: fallback intent classification and
wording grounded knowledge-base answers.
"""

import logging
import operator
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from sqlalchemy.orm import Session

from app.agent import replies
from app.agent.entities import extract_order_numbers, extract_reason, product_terms
from app.agent.guards import check_input, check_output
from app.agent.intents import ORDER_INTENTS, Intent, IntentClassifier
from app.agent.risk import assess
from app.integrations.remote import RemoteServices
from app.llm import ModelProvider
from app.models import User
from app.models.types import utcnow
from app.rag.answer import answer_question
from app.rag.store import KnowledgeStore, VectorStoreUnavailableError
from app.security import audit
from app.services import order_access
from app.services.tickets import TicketCategory
from app.tools import ToolContext, ToolResult, run_tool

logger = logging.getLogger(__name__)

_YES = re.compile(
    r"^\s*(yes|yeah|yep|yup|sure|ok|okay|please( do)?|go ahead|do it|haan|ha)\b", re.I
)
_NO = re.compile(r"^\s*(no|nope|nah|not now|no thanks|don'?t)\b", re.I)


@dataclass
class AgentContext:
    db: Session
    user: User
    conversation_id: int
    pending: dict[str, Any] | None = None  # follow-up state saved with the previous reply
    failed_turns: int = 0  # consecutive "unclear" turns before this one
    now: datetime = field(default_factory=utcnow)
    remote: RemoteServices | None = None  # live carrier lookups (Phase 8); None = stored only


class AgentState(TypedDict, total=False):
    raw_message: str
    message: str
    input_flags: list[str]
    intent: str
    confidence: float
    intent_source: str
    action: str  # confirm | decline | "" (normal)
    order_number: str | None
    reason: str | None
    risk: dict[str, Any]
    reply: str
    sources: list[dict[str, Any]]
    tool_calls: Annotated[list[dict[str, Any]], operator.add]
    pending: dict[str, Any] | None
    ticket: dict[str, Any] | None
    output_flags: list[str]


Runtime_ = Runtime[AgentContext]


def _tool(runtime: Runtime_, name: str, args: dict[str, Any]) -> tuple[ToolResult, dict[str, Any]]:
    ctx = runtime.context
    tc = ToolContext(
        db=ctx.db,
        user=ctx.user,
        now=ctx.now,
        conversation_id=ctx.conversation_id,
        remote=ctx.remote,
    )
    result = run_tool(name, args, tc)
    return result, {"tool": name, "ok": result.ok, "error_code": result.error_code}


class SupportAgent:
    def __init__(
        self,
        *,
        llm: ModelProvider | None,
        store: KnowledgeStore | None,
        classifier: IntentClassifier,
    ) -> None:
        self.llm = llm
        self.store = store
        self.classifier = classifier
        self.graph = self._build()

    # ---------- nodes ----------

    def input_guard(self, state: AgentState, runtime: Runtime_) -> dict:
        checked = check_input(state["raw_message"])
        if "injection_suspected" in checked.flags:
            ctx = runtime.context
            audit.record(
                ctx.db,
                "chat.injection_suspected",
                "denied",
                actor_user_id=ctx.user.id,
                resource_type="conversation",
                resource_id=ctx.conversation_id,
            )
        return {"message": checked.text, "input_flags": checked.flags, "tool_calls": []}

    def classify_intent(self, state: AgentState, runtime: Runtime_) -> dict:
        text, pending = state["message"], runtime.context.pending or {}
        orders = extract_order_numbers(text)
        order = orders[0] if orders else None
        reason = extract_reason(text)
        kind = pending.get("kind")
        short = len(text.split()) <= 6  # "yes" / "no thanks", not "no, I want a refund for..."
        if "self_harm" in state["input_flags"]:
            # Safety first: no pending-offer shortcut and no model call; assess_risk escalates.
            result = self.classifier.classify_without_llm(text)
            return {
                "intent": result.intent.value,
                "confidence": result.confidence,
                "intent_source": result.source,
                "action": "",
                "order_number": order,
                "reason": None,
            }

        if kind == "offer_ticket" and short and _YES.match(text):
            return {
                "intent": pending["intent"],
                "confidence": 1.0,
                "intent_source": "context",
                "action": "confirm",
                "order_number": pending.get("order_number"),
            }
        if kind == "offer_ticket" and short and _NO.match(text):
            return {
                "intent": pending["intent"],
                "confidence": 1.0,
                "intent_source": "context",
                "action": "decline",
                "order_number": None,
            }
        if kind == "await_order" and order:
            return {
                "intent": pending["intent"],
                "confidence": 0.9,
                "intent_source": "context",
                "action": "",
                "order_number": order,
                "reason": reason,
            }
        if kind == "await_reason" and reason:
            return {
                "intent": Intent.REFUND_REQUEST.value,
                "confidence": 0.9,
                "intent_source": "context",
                "action": "",
                "order_number": order or pending["order_number"],
                "reason": reason.value,
            }

        if "injection_suspected" in state["input_flags"]:
            # Rules and embeddings only: a manipulative message never reaches the model.
            result = self.classifier.classify_without_llm(text)
        else:
            result = self.classifier.classify(text)
        return {
            "intent": result.intent.value,
            "confidence": result.confidence,
            "intent_source": result.source,
            "action": "",
            "order_number": order,
            "reason": reason.value if reason else None,
        }

    def assess_risk(self, state: AgentState, runtime: Runtime_) -> dict:
        if state.get("action"):
            # A yes/no to our own offer: no amount or repeated-failure rules, but the text is
            # still screened ("no, I just want to die" must not be treated as a plain "no").
            risk = assess(state["message"], Intent.UNCLEAR)
        else:
            risk = assess(
                state["message"], Intent(state["intent"]), failed_turns=runtime.context.failed_turns
            )
        if "self_harm" in state["input_flags"]:  # detected on the untruncated text
            risk.reasons = ["self_harm", *(r for r in risk.reasons if r != "self_harm")]
            risk.escalate, risk.level = True, "critical"
            risk.ticket_category = TicketCategory.SAFETY_CONCERN
        if state["intent"] == Intent.HUMAN_HANDOFF and not risk.escalate:
            risk.escalate, risk.reasons = True, [*risk.reasons, "human_request"]
            risk.ticket_category = TicketCategory.HUMAN_REQUEST
            risk.level = "medium" if risk.level == "low" else risk.level
        if risk.escalate:
            ctx = runtime.context
            audit.record(
                ctx.db,
                "chat.escalation",
                "success",
                actor_user_id=ctx.user.id,
                resource_type="conversation",
                resource_id=ctx.conversation_id,
                details={"reasons": risk.reasons, "level": risk.level},
            )
        return {"risk": risk.as_dict()}

    def route(self, state: AgentState) -> str:
        if state["risk"]["escalate"]:  # before yes/no handling: safety outranks the offer
            return "escalate"
        if state.get("action") == "confirm":
            return "confirm_ticket"
        if state.get("action") == "decline":
            return "decline_offer"
        intent = Intent(state["intent"])
        if intent in ORDER_INTENTS:
            return "order_action" if state.get("order_number") else "ask_order"
        return {
            Intent.GREETING: "smalltalk",
            Intent.POLICY_QUESTION: "policy",
            Intent.PRODUCT_QUESTION: "product",
            Intent.LIST_ORDERS: "list_orders",
            Intent.OUT_OF_SCOPE: "out_of_scope",
        }.get(intent, "clarify")

    def smalltalk(self, state: AgentState) -> dict:
        return {"reply": replies.GREETING, "pending": None}

    def out_of_scope(self, state: AgentState) -> dict:
        return {"reply": replies.OUT_OF_SCOPE, "pending": None}

    def clarify(self, state: AgentState) -> dict:
        return {"reply": replies.CLARIFY, "pending": None}

    def decline_offer(self, state: AgentState) -> dict:
        return {"reply": replies.DECLINED_OFFER, "pending": None}

    def policy(self, state: AgentState, runtime: Runtime_) -> dict:
        if self.store is None:
            return {"reply": replies.KB_UNAVAILABLE, "pending": _offer_human()}
        try:
            result = answer_question(state["message"], store=self.store, llm=self.llm)
        except VectorStoreUnavailableError:
            # The vector store is down (Chroma server): say so and offer a person, never guess.
            return {"reply": replies.KB_UNAVAILABLE, "pending": _offer_human()}
        sources = [
            {"title": s.title, "source": s.source, "section": s.section, "score": s.score}
            for s in result.sources
        ]
        if result.mode == "refused":
            return {"reply": result.answer, "sources": [], "pending": _offer_human()}
        if result.mode == "extractive":
            # A quoted passage is the closest document text, not a written answer. Quotes made
            # while the model is down are not checked for relevance, so always offer a person.
            reply = f"{result.answer}\n\n{replies.EXTRACT_FOLLOW_UP}"
            return {"reply": reply, "sources": sources, "pending": _offer_human()}
        return {"reply": result.answer, "sources": sources, "pending": None}

    def product(self, state: AgentState, runtime: Runtime_) -> dict:
        lowered = state["message"].lower()
        kb_update = None
        if _CARE.search(lowered) and not _COMMERCE.search(lowered) and self.store is not None:
            # Remediation (F3): "how do I reset/clean/charge..." is answered by the care guide;
            # the catalogue listing is only the fallback when the guide has nothing.
            kb_update = self.policy(state, runtime)
            if kb_update.get("sources"):
                return kb_update
        calls = []
        for term in product_terms(state["message"]):
            result, call = _tool(runtime, "product_lookup", {"query": term})
            calls.append(call)
            if result.ok and result.data["products"]:
                return {
                    "reply": replies.products(result.data["products"]),
                    "tool_calls": calls,
                    "pending": None,
                }
        # Not a product we sell (or a general question): try the help documents instead.
        update = kb_update if kb_update is not None else self.policy(state, runtime)
        return {**update, "tool_calls": calls}

    def list_orders(self, state: AgentState, runtime: Runtime_) -> dict:
        result, call = _tool(runtime, "list_my_orders", {})
        text = (
            replies.orders_overview(result.data["orders"]) if result.ok else replies.TICKET_FAILED
        )
        return {"reply": text, "tool_calls": [call], "pending": None}

    def ask_order(self, state: AgentState, runtime: Runtime_) -> dict:
        result, call = _tool(runtime, "list_my_orders", {})
        orders = result.data["orders"] if result.ok else []
        return {
            "reply": replies.ask_order_number(orders),
            "tool_calls": [call],
            "pending": {"kind": "await_order", "intent": state["intent"]},
        }

    def order_action(self, state: AgentState, runtime: Runtime_) -> dict:
        intent, order = Intent(state["intent"]), state["order_number"]
        if intent is Intent.REFUND_REQUEST and not state.get("reason"):
            return {
                "reply": replies.REASON_QUESTION.format(order=order),
                "pending": {"kind": "await_reason", "order_number": order},
            }

        name, args = {
            Intent.ORDER_STATUS: ("order_status", {"order_number": order}),
            Intent.CANCEL_REQUEST: ("order_status", {"order_number": order}),
            Intent.RETURN_REQUEST: ("check_return_eligibility", {"order_number": order}),
            Intent.REFUND_REQUEST: (
                "check_refund_eligibility",
                {"order_number": order, "reason": state.get("reason")},
            ),
        }[intent]
        result, call = _tool(runtime, name, args)
        calls = [call]
        if not result.ok:
            if result.error_code == "order_not_found":
                listed, list_call = _tool(runtime, "list_my_orders", {})
                calls.append(list_call)
                orders = listed.data["orders"] if listed.ok else []
                return {
                    "reply": replies.ask_order_number(orders, not_found=order),
                    "tool_calls": calls,
                    "pending": {"kind": "await_order", "intent": intent.value},
                }
            return {
                "reply": result.message or replies.TICKET_FAILED,
                "tool_calls": calls,
                "pending": None,
            }

        data, pending = result.data, None
        if intent is Intent.ORDER_STATUS:
            text, offer = replies.order_status(data)
            if offer:
                pending = _offer(
                    "order_issue",
                    order,
                    f"Delayed parcel: order {order} is later "
                    "than the latest delivery estimate. Created from chat.",
                )
        elif intent is Intent.CANCEL_REQUEST:
            text, offer = replies.cancel_result(data)
            if offer:
                pending = _offer(
                    "order_issue",
                    order,
                    f"Cancellation request for order {order} "
                    f"(status: {data['status']}). Created from chat.",
                )
        elif intent is Intent.RETURN_REQUEST:
            text, category = replies.return_result(data)
            if category:
                pending = _offer(
                    category,
                    order,
                    f"{category.replace('_', ' ').capitalize()} "
                    f"for order {order}. Rule check: {data['code']}. Created from chat.",
                )
        else:
            text, category = replies.refund_result(data)
            if category:
                pending = _offer(
                    category,
                    order,
                    f"{category.replace('_', ' ').capitalize()} "
                    f"for order {order} (reason: {data['reason']}). Rule check: "
                    f"{data['code']}, estimated refund {data['estimated_refund']}. "
                    "Created from chat.",
                )
        return {"reply": text, "tool_calls": calls, "pending": pending}

    def confirm_ticket(self, state: AgentState, runtime: Runtime_) -> dict:
        offer = runtime.context.pending or {}
        order = offer.get("order_number")
        args = {
            "category": offer["category"],
            "summary": offer["summary"],
            "idempotency_key": (
                f"c{runtime.context.conversation_id}-{offer['category']}-{order or 'none'}"
            ),
        }
        if order:
            args["order_number"] = order
        result, call = _tool(runtime, "create_support_ticket", args)
        if not result.ok:
            return {"reply": replies.TICKET_FAILED, "tool_calls": [call], "pending": None}
        return {
            "reply": replies.ticket_created(result.data),
            "tool_calls": [call],
            "ticket": result.data,
            "pending": None,
        }

    def escalate(self, state: AgentState, runtime: Runtime_) -> dict:
        risk = state["risk"]
        reasons = risk["reasons"]
        category = risk["ticket_category"] or TicketCategory.HUMAN_REQUEST.value
        summary = (
            f"Escalated from chat ({', '.join(reasons)}). "
            f"Customer message: {state['message'][:1500]}"
        )
        args = {
            "category": category,
            "summary": summary,
            "idempotency_key": f"c{runtime.context.conversation_id}-esc-{category}",
        }
        calls = []
        result = None
        if state.get("order_number"):
            result, call = _tool(
                runtime, "create_support_ticket", {**args, "order_number": state["order_number"]}
            )
            calls.append(call)
        if result is None or (not result.ok and result.error_code == "order_not_found"):
            result, call = _tool(runtime, "create_support_ticket", args)
            calls.append(call)

        intro = next(
            (replies.ESCALATION_INTRO[r] for r in reasons if r in replies.ESCALATION_INTRO),
            replies.ESCALATION_INTRO["human_request"],
        )
        if result.ok:
            text = f"{intro} {replies.ticket_created(result.data)}"
            return {"reply": text, "tool_calls": calls, "ticket": result.data, "pending": None}
        return {"reply": f"{intro} {replies.TICKET_FAILED}", "tool_calls": calls, "pending": None}

    def output_guard(self, state: AgentState, runtime: Runtime_) -> dict:
        ctx = runtime.context
        own = {o.order_number for o in order_access.list_orders(ctx.db, ctx.user)}
        # Echoing a number the customer typed is fine (its data is still ownership-checked).
        own |= set(extract_order_numbers(state.get("message", "")))
        reply, problems = check_output(state.get("reply") or replies.CLARIFY, own)
        if problems:
            logger.warning("output guard replaced a reply: %s", problems)
            audit.record(
                ctx.db,
                "chat.output_blocked",
                "denied",
                actor_user_id=ctx.user.id,
                resource_type="conversation",
                resource_id=ctx.conversation_id,
                details={"problems": problems},
            )
        return {"reply": reply, "output_flags": problems}

    # ---------- graph ----------

    def _build(self) -> Any:
        g = StateGraph(AgentState, context_schema=AgentContext)
        branches = [
            "escalate",
            "confirm_ticket",
            "decline_offer",
            "smalltalk",
            "policy",
            "product",
            "list_orders",
            "ask_order",
            "order_action",
            "out_of_scope",
            "clarify",
        ]
        for name in ["input_guard", "classify_intent", "assess_risk", *branches, "output_guard"]:
            g.add_node(name, getattr(self, name))
        g.add_edge(START, "input_guard")
        g.add_edge("input_guard", "classify_intent")
        g.add_edge("classify_intent", "assess_risk")
        g.add_conditional_edges("assess_risk", self.route, {b: b for b in branches})
        for b in branches:
            g.add_edge(b, "output_guard")
        g.add_edge("output_guard", END)
        return g.compile()

    def run(self, message: str, context: AgentContext) -> AgentState:
        return self.graph.invoke({"raw_message": message}, context=context)


# Product usage, care and troubleshooting wording (remediation F3).
_CARE = re.compile(
    r"\b(how (do|can|should|to)( i| you)?|can i|should i|is it (ok|okay|safe|fine)|"
    r"(ok|okay|safe|fine) to|reset|pair|pairing|connect|clean|cleaning|wash|washing|descale|"
    r"charg(e|ing)|waterproof|water[- ]?resistant|splash|shower|swim\w*|rain|hot|heat\w*|"
    r"overheat\w*|not working|stopped working|won'?t (turn|switch|charge|connect|pair)|"
    r"doesn'?t (work|charge|connect)|care|iron|tumble|dryer|troubleshoot\w*)\b"
)
_COMMERCE = re.compile(
    r"\b(price|cost|how much|in stock|out of stock|available|availability|buy|sell|discount)\b"
)


def _offer(category: str, order: str | None, summary: str) -> dict[str, Any]:
    return {
        "kind": "offer_ticket",
        "intent": "ticket_offer",
        "category": category,
        "order_number": order,
        "summary": summary,
    }


def _offer_human() -> dict[str, Any]:
    return _offer(
        "human_request",
        None,
        "Customer asked a question the help documents could "
        "not answer and accepted an offer to talk to an agent. Created from chat.",
    )
