"""In-memory drop-in for store.py. Same function names, no Firestore.

Activated by LOCAL_MODE=1. State lives for the life of the process — enough
for a demo; nothing here is meant to persist.
"""
import datetime as dt
import uuid
from typing import Any, Optional

import config

FAR_FUTURE = dt.datetime(2999, 1, 1, tzinfo=dt.timezone.utc)
ACTIVE_STATUSES = {"open", "contacted", "promised", "plan"}
TERMINAL_STATUSES = {"paid", "disputed", "stopped"}

_M: dict[str, dict] = {}
_I: dict[str, dict] = {}
_MSG: dict[str, dict] = {}
_D: dict[str, dict] = {}


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def db():  # only used by main.index() to list merchants
    class _Snap:
        def __init__(self, k, v): self.id, self._v = k, v
        def to_dict(self): return self._v

    class _Coll:
        def limit(self, n): return self
        def stream(self): return [_Snap(k, v) for k, v in _M.items()]

    class _DB:
        def collection(self, name): return _Coll()
    return _DB()


def upsert_merchant(slug, name, contact_email, timezone="America/New_York",
                    take_rate=0.08, platform_fee_cents=9900) -> dict:
    doc = {"slug": slug, "name": name, "contact_email": contact_email,
           "timezone": timezone, "take_rate": take_rate,
           "platform_fee_cents": platform_fee_cents,
           "policy": dict(config.DEFAULT_POLICY), "created_at": utcnow()}
    _M[slug] = {**_M.get(slug, {}), **doc}
    return _M[slug]


def get_merchant(slug): return _M.get(slug)


def add_invoice(merchant, debtor_name, debtor_email, amount_cents, invoice_no,
                due_at, stripe_link="") -> str:
    iid = uuid.uuid4().hex[:12]
    _I[iid] = {"id": iid, "merchant": merchant, "debtor_name": debtor_name,
               "debtor_email": debtor_email, "amount_cents": amount_cents,
               "invoice_no": invoice_no, "due_at": due_at, "status": "open",
               "contact_count": 0, "last_contact_at": None,
               "next_action_at": utcnow(), "promise": None,
               "stripe_link": stripe_link, "recovered_cents": 0,
               "created_at": utcnow()}
    return iid


def get_invoice(iid): return _I.get(iid)


def update_invoice(iid, **fields):
    if iid in _I: _I[iid].update(fields)


def park_invoice(iid, status):
    update_invoice(iid, status=status, next_action_at=FAR_FUTURE)


def due_invoices(now, limit=50):
    rows = [i for i in _I.values()
            if i["next_action_at"] <= now and i["status"] in ACTIVE_STATUSES]
    rows.sort(key=lambda r: r["next_action_at"])
    return rows[:limit]


def invoices_for(merchant): return [i for i in _I.values() if i["merchant"] == merchant]


def invoice_by_email(email):
    rows = [i for i in _I.values() if i["debtor_email"] == email.lower()]
    active = [r for r in rows if r["status"] in ACTIVE_STATUSES]
    return active[0] if active else (rows[0] if rows else None)


def log_message(invoice, direction, subject, body, provider_id="") -> str:
    mid = uuid.uuid4().hex[:12]
    _MSG[mid] = {"id": mid, "invoice": invoice, "direction": direction,
                 "subject": subject, "body": body, "provider_id": provider_id,
                 "ts": utcnow()}
    return mid


def messages_for(invoice, limit=10):
    rows = sorted((m for m in _MSG.values() if m["invoice"] == invoice),
                  key=lambda r: r["ts"])
    return rows[-limit:]


def log_decision(invoice, merchant, kind, model, output, reasoning, confidence,
                 guard_verdict, latency_ms, input_tokens=0, output_tokens=0,
                 input_digest="") -> str:
    did = uuid.uuid4().hex[:12]
    _D[did] = {"id": did, "invoice": invoice, "merchant": merchant, "kind": kind,
               "model": model, "prompt_version": config.PROMPT_VERSION,
               "policy_version": config.POLICY_VERSION,
               "input_digest": input_digest, "output": output,
               "reasoning": reasoning, "confidence": confidence,
               "guard_verdict": guard_verdict, "human_override": False,
               "override_note": "", "latency_ms": latency_ms,
               "input_tokens": input_tokens, "output_tokens": output_tokens,
               "ts": utcnow()}
    return did


def recent_decisions(limit=60, merchant=None):
    rows = [d for d in _D.values() if not merchant or d["merchant"] == merchant]
    rows.sort(key=lambda r: r["ts"], reverse=True)
    return rows[:limit]


def override_decision(did, note):
    if did in _D:
        _D[did].update(human_override=True, override_note=note, overridden_at=utcnow())


def autonomy_stats(merchant=None):
    rows = [d for d in _D.values() if not merchant or d["merchant"] == merchant]
    total = len(rows)
    overrides = sum(1 for r in rows if r["human_override"])
    vetoes = sum(1 for r in rows if str(r["guard_verdict"]).startswith("veto"))
    return {"total": total, "overrides": overrides, "vetoes": vetoes,
            "autonomy_pct": round(100.0 * (1 - overrides / total), 1) if total else 100.0}
