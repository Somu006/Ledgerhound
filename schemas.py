"""Structured-output contracts. Gemini fills these directly -- no parsing, no regex."""
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class Action(str, Enum):
    SEND = "send"
    WAIT = "wait"
    ESCALATE = "escalate_to_merchant"
    STOP = "stop"


class Tone(str, Enum):
    WARM = "warm"
    NEUTRAL = "neutral"
    FIRM = "firm"


class PaymentPlan(BaseModel):
    months: int = Field(description="Number of monthly installments, 2-3.")
    first_payment_pct: float = Field(
        description="Fraction of the balance due immediately, 0.25-1.0."
    )


class Outreach(BaseModel):
    """The agent's decision about a single overdue invoice at a single moment."""

    action: Action
    subject: str = Field(description="Email subject. Empty when action is not 'send'.")
    body: str = Field(
        description="Plain-text email body. No payment link -- it is appended by the system."
    )
    tone: Tone
    next_action_days: int = Field(
        description="Days to wait before reconsidering this invoice, 1-14."
    )
    offer_plan: Optional[PaymentPlan] = None
    reasoning: str = Field(description="One paragraph explaining the choice.")
    confidence: float = Field(description="0.0-1.0 confidence in this action.")


class Intent(str, Enum):
    PROMISE_TO_PAY = "promise_to_pay"
    DISPUTE = "dispute"
    PARTIAL_OFFER = "partial_offer"
    QUESTION = "question"
    ALREADY_PAID = "already_paid"
    HOSTILE = "hostile"
    UNSUBSCRIBE = "unsubscribe"


class ReplyRead(BaseModel):
    """Classification of an inbound debtor reply."""

    intent: Intent
    promised_amount_cents: Optional[int] = None
    promised_date: Optional[str] = Field(
        default=None, description="ISO date YYYY-MM-DD if a date was stated."
    )
    dispute_reason: Optional[str] = None
    summary: str = Field(description="One sentence, merchant-facing.")
    confidence: float


class Review(BaseModel):
    """Pre-send policy review of a drafted email. AI checking AI."""

    approved: bool
    violation: Optional[str] = Field(
        default=None, description="Short rule name if rejected, else null."
    )
    note: str
