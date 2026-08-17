"""Firestore access. Queries are deliberately equality-or-single-inequality only,
so the app runs with zero composite indexes -- nothing to provision mid-hackathon."""
import datetime as dt
import uuid
from typing import Any, Optional

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

import config

# Terminal invoices get parked here so they fall out of the "due" inequality scan.
FAR_FUTURE = dt.datetime(2999, 1, 1, tzinfo=dt.timezone.utc)

ACTIVE_STATUSES = {"open", "contacted", "promised", "plan"}
TERMINAL_STATUSES = {"paid", "disputed", "stopped"}

_db: Optional[firestore.Client] = None


def db() -> firestore.Client:
    global _db
    if _db is None:
        _db = firestore.Client()
    return _db


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


# --------------------------------------------------------------------- merchants

def upsert_merchant(slug: str, name: str, contact_email: str,
                    timezone: str = "America/New_York",
                    take_rate: float = 0.08,
                    platform_fee_cents: int = 9900) -> dict:
    doc = {
        "slug": slug,
        "name": name,
        "contact_email": contact_email,
        "timezone": timezone,
        "take_rate": take_rate,
        "platform_fee_cents": platform_fee_cents,
        "policy": dict(config.DEFAULT_POLICY),
        "created_at": utcnow(),
    }
    db().collection("merchants").document(slug).set(doc, merge=True)
    return doc


def get_merchant(slug: str) -> Optional[dict]:
    snap = db().collection("merchants").document(slug).get()
    return snap.to_dict() if snap.exists else None


# ---------------------------------------------------------------------- invoices

def add_invoice(merchant: str, debtor_name: str, debtor_email: str,
                amount_cents: int, invoice_no: str, due_at: dt.datetime,
                stripe_link: str = "") -> str:
    inv_id = uuid.uuid4().hex[:12]
    db().collection("invoices").document(inv_id).set({
        "id": inv_id,
        "merchant": merchant,
        "debtor_name": debtor_name,
        "debtor_email": debtor_email,
        "amount_cents": amount_cents,
        "invoice_no": invoice_no,
        "due_at": due_at,
        "status": "open",
        "contact_count": 0,
        "last_contact_at": None,
        "next_action_at": utcnow(),      # eligible on the very next tick
        "promise": None,
        "stripe_link": stripe_link,
        "recovered_cents": 0,
        "created_at": utcnow(),
    })
    return inv_id


def get_invoice(inv_id: str) -> Optional[dict]:
    snap = db().collection("invoices").document(inv_id).get()
    return snap.to_dict() if snap.exists else None


def update_invoice(inv_id: str, **fields: Any) -> None:
    db().collection("invoices").document(inv_id).update(fields)


def park_invoice(inv_id: str, status: str) -> None:
    """Move an invoice out of the working set."""
    update_invoice(inv_id, status=status, next_action_at=FAR_FUTURE)


def due_invoices(now: dt.datetime, limit: int = 50) -> list[dict]:
    q = (db().collection("invoices")
         .where(filter=FieldFilter("next_action_at", "<=", now))
         .order_by("next_action_at")
         .limit(limit))
    return [d.to_dict() for d in q.stream()
            if d.to_dict().get("status") in ACTIVE_STATUSES]


def invoices_for(merchant: str) -> list[dict]:
    q = db().collection("invoices").where(filter=FieldFilter("merchant", "==", merchant))
    return [d.to_dict() for d in q.stream()]


def invoice_by_email(debtor_email: str) -> Optional[dict]:
    """Fallback lookup when an inbound reply carries no invoice tag."""
    q = (db().collection("invoices")
         .where(filter=FieldFilter("debtor_email", "==", debtor_email.lower()))
         .limit(10))
    rows = [d.to_dict() for d in q.stream()]
    active = [r for r in rows if r.get("status") in ACTIVE_STATUSES]
    return active[0] if active else (rows[0] if rows else None)


# ---------------------------------------------------------------------- messages

def log_message(invoice: str, direction: str, subject: str, body: str,
                provider_id: str = "") -> str:
    mid = uuid.uuid4().hex[:12]
    db().collection("messages").document(mid).set({
        "id": mid,
        "invoice": invoice,
        "direction": direction,
        "subject": subject,
        "body": body,
        "provider_id": provider_id,
        "ts": utcnow(),
    })
    return mid


def messages_for(invoice: str, limit: int = 10) -> list[dict]:
    q = (db().collection("messages")
         .where(filter=FieldFilter("invoice", "==", invoice))
         .limit(50))
    rows = [d.to_dict() for d in q.stream()]
    rows.sort(key=lambda r: r["ts"])
    return rows[-limit:]


# --------------------------------------------------------------------- decisions
# Append-only. Never deleted. This collection IS the AI-native-operations evidence.

def log_decision(invoice: str, merchant: str, kind: str, model: str,
                 output: dict, reasoning: str, confidence: float,
                 guard_verdict: str, latency_ms: int,
                 input_tokens: int = 0, output_tokens: int = 0,
                 input_digest: str = "") -> str:
    did = uuid.uuid4().hex[:12]
    db().collection("decisions").document(did).set({
        "id": did,
        "invoice": invoice,
        "merchant": merchant,
        "kind": kind,
        "model": model,
        "prompt_version": config.PROMPT_VERSION,
        "policy_version": config.POLICY_VERSION,
        "input_digest": input_digest,
        "output": output,
        "reasoning": reasoning,
        "confidence": confidence,
        "guard_verdict": guard_verdict,
        "human_override": False,
        "override_note": "",
        "latency_ms": latency_ms,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "ts": utcnow(),
    })
    return did


def recent_decisions(limit: int = 60, merchant: Optional[str] = None) -> list[dict]:
    q = (db().collection("decisions")
         .order_by("ts", direction=firestore.Query.DESCENDING)
         .limit(limit * 3 if merchant else limit))
    rows = [d.to_dict() for d in q.stream()]
    if merchant:
        rows = [r for r in rows if r.get("merchant") == merchant]
    return rows[:limit]


def override_decision(decision_id: str, note: str) -> None:
    db().collection("decisions").document(decision_id).update({
        "human_override": True,
        "override_note": note,
        "overridden_at": utcnow(),
    })


def autonomy_stats(merchant: Optional[str] = None) -> dict:
    q = db().collection("decisions").limit(2000)
    rows = [d.to_dict() for d in q.stream()]
    if merchant:
        rows = [r for r in rows if r.get("merchant") == merchant]
    total = len(rows)
    overrides = sum(1 for r in rows if r.get("human_override"))
    vetoes = sum(1 for r in rows if str(r.get("guard_verdict", "")).startswith("veto"))
    return {
        "total": total,
        "overrides": overrides,
        "vetoes": vetoes,
        "autonomy_pct": round(100.0 * (1 - overrides / total), 1) if total else 100.0,
    }
