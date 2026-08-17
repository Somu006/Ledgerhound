"""Deterministic policy guard. Zero LLM calls.

The model proposes; this disposes. Every veto is written to the decision ledger,
so the record shows the agent being overruled by its own safety layer.
"""
import datetime as dt
import re
from dataclasses import dataclass
from typing import Optional
from zoneinfo import ZoneInfo

# Claims the agent may never make. Keeps us clear of implied legal threats.
BANNED = re.compile(
    r"legal action|lawsuit|sue you|attorney|credit bureau|credit report|"
    r"collections agency|garnish|police|criminal|fraud|blacklist",
    re.IGNORECASE,
)


@dataclass
class Verdict:
    allow: bool
    rule: str = ""
    retry_at: Optional[dt.datetime] = None   # when to reconsider, if deferred
    park: Optional[str] = None               # terminal status, if finished

    @property
    def label(self) -> str:
        return "allow" if self.allow else f"veto:{self.rule}"


def _allow() -> Verdict:
    return Verdict(True)


def _veto(rule: str, retry_at=None, park=None) -> Verdict:
    return Verdict(False, rule, retry_at, park)


def _now_local(tz_name: str) -> dt.datetime:
    try:
        return dt.datetime.now(ZoneInfo(tz_name))
    except Exception:
        return dt.datetime.now(dt.timezone.utc)


def _next_window_open(local_now: dt.datetime, window: list) -> dt.datetime:
    start, end = int(window[0]), int(window[1])
    target = local_now.replace(hour=start, minute=0, second=0, microsecond=0)
    if local_now.hour >= end:
        target += dt.timedelta(days=1)
    # Skip weekends -- B2B debtors do not read invoice mail on Sunday.
    while target.weekday() >= 5:
        target += dt.timedelta(days=1)
    return target.astimezone(dt.timezone.utc)


def policy_guard(decision, inv: dict, policy: dict, tz_name: str) -> Verdict:
    now_utc = dt.datetime.now(dt.timezone.utc)

    if inv.get("status") in ("paid", "disputed", "stopped"):
        return _veto("terminal_status", park=inv.get("status"))

    action = getattr(decision.action, "value", decision.action)

    if action == "stop":
        return _veto("agent_requested_stop", park="stopped")
    if action == "escalate_to_merchant":
        return _veto("agent_escalated", park="stopped")
    if action == "wait":
        days = max(1, min(14, int(decision.next_action_days or 3)))
        return _veto("agent_chose_wait", retry_at=now_utc + dt.timedelta(days=days))

    # --- from here on, the agent wants to send ---

    if inv.get("contact_count", 0) >= int(policy["max_contacts"]):
        return _veto("contact_cap", park="stopped")

    last = inv.get("last_contact_at")
    if last is not None:
        if last.tzinfo is None:
            last = last.replace(tzinfo=dt.timezone.utc)
        elapsed_h = (now_utc - last).total_seconds() / 3600.0
        min_h = float(policy["min_hours_between"])
        if elapsed_h < min_h:
            return _veto("min_interval",
                         retry_at=last + dt.timedelta(hours=min_h))

    local_now = _now_local(tz_name)
    start, end = policy["send_window"]
    if not (int(start) <= local_now.hour < int(end)) or local_now.weekday() >= 5:
        return _veto("quiet_hours",
                     retry_at=_next_window_open(local_now, policy["send_window"]))

    plan = getattr(decision, "offer_plan", None)
    if plan is not None:
        if plan.months > int(policy["max_plan_months"]):
            return _veto("plan_too_long", retry_at=now_utc + dt.timedelta(days=1))
        if plan.first_payment_pct < float(policy["min_plan_pct"]):
            return _veto("plan_first_payment_too_small",
                         retry_at=now_utc + dt.timedelta(days=1))

    blob = f"{decision.subject}\n{decision.body}"
    if BANNED.search(blob):
        return _veto("prohibited_claim", retry_at=now_utc + dt.timedelta(hours=6))

    if not decision.subject.strip() or not decision.body.strip():
        return _veto("empty_draft", retry_at=now_utc + dt.timedelta(hours=6))

    tone = getattr(decision.tone, "value", decision.tone)
    ceiling = policy.get("tone_ceiling", "firm")
    order = {"warm": 0, "neutral": 1, "firm": 2}
    if order.get(tone, 0) > order.get(ceiling, 2):
        return _veto("tone_above_ceiling", retry_at=now_utc + dt.timedelta(hours=6))

    return _allow()
