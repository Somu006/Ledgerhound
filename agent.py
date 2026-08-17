"""The loop. Decide -> guard -> review -> act, and log every step of it.

Invariant: a decision row is written for every Gemini call, whether or not the
action was taken. The ledger must never be quieter than the agent.
"""
import datetime as dt

import config
import gemini
import guard
import mailer
import config as _cfg
if _cfg.LOCAL_MODE:
    import memstore as store
else:
    import store


def _days_overdue(inv: dict) -> int:
    due = inv.get("due_at")
    if not due:
        return 0
    if due.tzinfo is None:
        due = due.replace(tzinfo=dt.timezone.utc)
    return max(0, (store.utcnow() - due).days)


def _apply_verdict(inv: dict, verdict: guard.Verdict) -> None:
    """A vetoed invoice must always move -- parked or rescheduled. Never left hot."""
    if verdict.park:
        store.park_invoice(inv["id"], verdict.park)
    else:
        retry = verdict.retry_at or (store.utcnow() + dt.timedelta(hours=6))
        store.update_invoice(inv["id"], next_action_at=retry)


def work_invoice(inv: dict) -> dict:
    merchant = store.get_merchant(inv["merchant"])
    if not merchant:
        store.park_invoice(inv["id"], "stopped")
        return {"invoice": inv["id"], "result": "no_merchant"}

    inv["days_overdue"] = _days_overdue(inv)
    history = store.messages_for(inv["id"], limit=10)

    # --- 1. decide -------------------------------------------------------
    decision, meta = gemini.decide_outreach(inv, merchant, history)
    if decision is None:
        store.update_invoice(inv["id"],
                             next_action_at=store.utcnow() + dt.timedelta(hours=2))
        return {"invoice": inv["id"], "result": "model_returned_nothing"}

    # --- 2. guard (deterministic) ---------------------------------------
    verdict = guard.policy_guard(decision, inv, merchant["policy"], merchant["timezone"])

    # --- 3. pre-send review (AI checking AI) ----------------------------
    review_note = ""
    if verdict.allow:
        review, rmeta = gemini.review_draft(decision, merchant)
        if review is not None:
            store.log_decision(
                invoice=inv["id"], merchant=inv["merchant"], kind="review",
                model=rmeta["model"], output=review.model_dump(),
                reasoning=review.note, confidence=1.0,
                guard_verdict="allow" if review.approved else f"veto:{review.violation}",
                latency_ms=rmeta["latency_ms"],
                input_tokens=rmeta["input_tokens"], output_tokens=rmeta["output_tokens"],
                input_digest=rmeta["input_digest"],
            )
            if not review.approved:
                verdict = guard.Verdict(
                    False, f"reviewer:{review.violation or 'rejected'}",
                    retry_at=store.utcnow() + dt.timedelta(hours=6))
                review_note = review.note

    # --- 4. act ----------------------------------------------------------
    sent, provider = False, ""
    if verdict.allow:
        sent, provider = mailer.send(inv, merchant, decision.subject, decision.body)
        if sent:
            store.log_message(inv["id"], "out", decision.subject, decision.body, provider)
            store.update_invoice(
                inv["id"],
                status="contacted",
                contact_count=inv.get("contact_count", 0) + 1,
                last_contact_at=store.utcnow(),
                next_action_at=store.utcnow() + dt.timedelta(
                    days=max(1, min(14, decision.next_action_days))),
            )
        else:
            # Send failed (or DRY_RUN). Do not burn a contact; retry shortly.
            # In DRY_RUN the invoice stays eligible so every tick re-decides it.
            retry = dt.timedelta(seconds=0) if config.DRY_RUN else dt.timedelta(minutes=30)
            verdict = guard.Verdict(False, f"send_failed:{provider.split(':')[0]}",
                                    retry_at=store.utcnow() + retry)

    if not verdict.allow:
        _apply_verdict(inv, verdict)
        if verdict.rule in ("agent_escalated", "prohibited_claim") or \
           verdict.rule.startswith("reviewer:"):
            mailer.notify_merchant(
                merchant,
                f"Needs your eyes: invoice {inv['invoice_no']} ({inv['debtor_name']})",
                f"The agent stopped on this invoice.\n\nRule: {verdict.rule}\n"
                f"Agent reasoning: {decision.reasoning}\n{review_note}\n\n"
                f"Dashboard: {config.BASE_URL}/m/{merchant['slug']}",
            )

    # --- 5. log the outreach decision (always) --------------------------
    store.log_decision(
        invoice=inv["id"], merchant=inv["merchant"], kind="outreach",
        model=meta["model"], output=decision.model_dump(mode="json"),
        reasoning=decision.reasoning, confidence=decision.confidence,
        guard_verdict=verdict.label, latency_ms=meta["latency_ms"],
        input_tokens=meta["input_tokens"], output_tokens=meta["output_tokens"],
        input_digest=meta["input_digest"],
    )

    return {
        "invoice": inv["id"],
        "invoice_no": inv["invoice_no"],
        "action": getattr(decision.action, "value", decision.action),
        "verdict": verdict.label,
        "sent": sent,
    }


def tick(limit: int = 25) -> list[dict]:
    out = []
    for inv in store.due_invoices(store.utcnow(), limit=limit):
        try:
            out.append(work_invoice(inv))
        except Exception as e:  # noqa: BLE001 -- one bad invoice must not stall the tick
            back = dt.timedelta(minutes=2) if config.DRY_RUN else dt.timedelta(hours=1)
            store.update_invoice(inv["id"], next_action_at=store.utcnow() + back)
            out.append({"invoice": inv["id"], "result": f"error:{e}"})
    return out


def handle_reply(inv: dict, reply_body: str) -> dict:
    """Second decision point: read the debtor's reply and change course."""
    merchant = store.get_merchant(inv["merchant"])
    store.log_message(inv["id"], "in", "(reply)", reply_body)

    read, meta = gemini.classify_reply(inv, reply_body)
    if read is None:
        return {"result": "unclassified"}

    intent = getattr(read.intent, "value", read.intent)
    updates: dict = {}
    verdict = "allow"

    if intent in ("dispute", "hostile", "unsubscribe"):
        # Hard stop. This is the trust guarantee -- it runs before anything else.
        store.park_invoice(inv["id"], "disputed" if intent == "dispute" else "stopped")
        verdict = f"halt:{intent}"
        if merchant:
            mailer.notify_merchant(
                merchant,
                f"Stopped: {inv['debtor_name']} responded to invoice {inv['invoice_no']}",
                f"Intent detected: {intent}\n{read.summary}\n"
                f"Reason: {read.dispute_reason or 'n/a'}\n\n"
                f"All outreach on this invoice has stopped. Nothing further will be "
                f"sent without your say-so.\n\nDashboard: {config.BASE_URL}/m/{merchant['slug']}",
            )
    elif intent == "already_paid":
        store.park_invoice(inv["id"], "stopped")
        verdict = "halt:claims_paid"
        if merchant:
            mailer.notify_merchant(
                merchant,
                f"Claims paid: invoice {inv['invoice_no']}",
                f"{read.summary}\n\nOutreach paused pending your confirmation.",
            )
    elif intent == "promise_to_pay":
        when = read.promised_date
        updates["status"] = "promised"
        updates["promise"] = {
            "amount_cents": read.promised_amount_cents or inv["amount_cents"],
            "date": when,
        }
        try:
            target = dt.datetime.fromisoformat(when).replace(tzinfo=dt.timezone.utc)
            updates["next_action_at"] = target + dt.timedelta(days=1)
        except Exception:  # noqa: BLE001
            updates["next_action_at"] = store.utcnow() + dt.timedelta(days=7)
    elif intent == "partial_offer":
        updates["status"] = "plan"
        updates["next_action_at"] = store.utcnow() + dt.timedelta(hours=2)
    else:  # question
        updates["next_action_at"] = store.utcnow() + dt.timedelta(hours=2)

    if updates:
        store.update_invoice(inv["id"], **updates)

    store.log_decision(
        invoice=inv["id"], merchant=inv["merchant"], kind="classify",
        model=meta["model"], output=read.model_dump(mode="json"),
        reasoning=read.summary, confidence=read.confidence,
        guard_verdict=verdict, latency_ms=meta["latency_ms"],
        input_tokens=meta["input_tokens"], output_tokens=meta["output_tokens"],
        input_digest=meta["input_digest"],
    )
    return {"invoice": inv["id"], "intent": intent, "verdict": verdict}
