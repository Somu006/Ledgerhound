"""Ledgerhound — API + agent + dashboard in one Cloud Run service."""
import csv
import datetime as dt
import io

from fastapi import FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

import agent
import billing
import config
import config as _cfg
if _cfg.LOCAL_MODE:
    import memstore as store
else:
    import store

app = FastAPI(title="Ledgerhound")
templates = Jinja2Templates(directory="templates")


@app.on_event("startup")
def _seed_local_demo():
    """LOCAL_MODE only: one merchant + seed.csv so the dashboard has something on load."""
    if not config.LOCAL_MODE or store.get_merchant("acme-supply"):
        return
    m = store.upsert_merchant("acme-supply", "Acme Supply Co", "owner@acme.example")
    try:
        with open("seed.csv", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                store.add_invoice(
                    merchant="acme-supply",
                    debtor_name=row["debtor_name"].strip(),
                    debtor_email=row["debtor_email"].strip().lower(),
                    amount_cents=int(round(float(row["amount"]) * 100)),
                    invoice_no=row["invoice_no"].strip(),
                    due_at=dt.datetime.fromisoformat(row["due_date"].strip()).replace(
                        tzinfo=dt.timezone.utc),
                )
    except FileNotFoundError:
        pass


@app.post("/demo/reply/{inv_id}")
async def demo_reply(inv_id: str, body: str = Form(...), merchant: str = Form("")):
    """Simulate a debtor reply from the dashboard (LOCAL_MODE demo aid)."""
    inv = store.get_invoice(inv_id)
    if not inv:
        raise HTTPException(404, "no invoice")
    agent.handle_reply(inv, body)
    return RedirectResponse(f"/m/{merchant or inv['merchant']}", status_code=303)


@app.post("/demo/tick")
def demo_tick(merchant: str = Form("")):
    agent.tick()
    return RedirectResponse(f"/m/{merchant}", status_code=303)


@app.get("/healthz")
def healthz():
    return {"ok": True, "dry_run": config.DRY_RUN}


# ------------------------------------------------------------------ onboarding

@app.post("/merchants")
def create_merchant(slug: str = Form(...), name: str = Form(...),
                    contact_email: str = Form(...),
                    timezone: str = Form("America/New_York"),
                    take_rate: float = Form(0.08)):
    store.upsert_merchant(slug, name, contact_email, timezone, take_rate)
    return RedirectResponse(f"/m/{slug}", status_code=303)


@app.post("/ingest")
async def ingest(merchant: str = Form(...), file: UploadFile = None):
    """CSV: debtor_name,debtor_email,amount,invoice_no,due_date(YYYY-MM-DD)"""
    m = store.get_merchant(merchant)
    if not m:
        raise HTTPException(404, f"no merchant '{merchant}'")

    raw = (await file.read()).decode("utf-8-sig")
    created = []
    for row in csv.DictReader(io.StringIO(raw)):
        if not row.get("debtor_email"):
            continue
        amount_cents = int(round(float(str(row["amount"]).replace("$", "").replace(",", "")) * 100))
        due_at = dt.datetime.fromisoformat(row["due_date"].strip()).replace(
            tzinfo=dt.timezone.utc)
        inv_id = store.add_invoice(
            merchant=merchant,
            debtor_name=row["debtor_name"].strip(),
            debtor_email=row["debtor_email"].strip().lower(),
            amount_cents=amount_cents,
            invoice_no=str(row["invoice_no"]).strip(),
            due_at=due_at,
        )
        link = billing.payment_link(m["name"], row["invoice_no"], amount_cents, inv_id)
        if link:
            store.update_invoice(inv_id, stripe_link=link)
        created.append(inv_id)

    return RedirectResponse(f"/m/{merchant}", status_code=303)


# ------------------------------------------------------------------- the agent

@app.post("/tick")
def tick(limit: int = 25):
    """Called by Cloud Scheduler every 5 minutes."""
    return {"worked": agent.tick(limit=limit)}


@app.post("/inbound")
async def inbound(request: Request):
    """Resend inbound webhook. Tolerant of payload shape."""
    payload = await request.json()
    data = payload.get("data", payload)

    body = (data.get("text") or data.get("body") or data.get("html") or "")[:8000]
    from_email = ""
    frm = data.get("from")
    if isinstance(frm, dict):
        from_email = frm.get("email", "")
    elif isinstance(frm, str):
        from_email = frm.split("<")[-1].strip("<> ")

    inv_id = (data.get("headers") or {}).get("X-Invoice-Id", "")
    inv = store.get_invoice(inv_id) if inv_id else None
    if not inv and from_email:
        inv = store.invoice_by_email(from_email.lower())
    if not inv:
        return JSONResponse({"result": "no_matching_invoice"}, status_code=202)

    return agent.handle_reply(inv, body)


# --------------------------------------------------------------------- payment

@app.post("/stripe-webhook")
async def stripe_webhook(request: Request):
    event = billing.verify_webhook(
        await request.body(), request.headers.get("stripe-signature", ""))
    if event is None:
        raise HTTPException(400, "bad signature")

    if event["type"] in ("checkout.session.completed", "payment_intent.succeeded"):
        obj = event["data"]["object"]
        inv_id = (obj.get("metadata") or {}).get("invoice_id")
        inv = store.get_invoice(inv_id) if inv_id else None
        if inv:
            paid = obj.get("amount_total") or obj.get("amount_received") or inv["amount_cents"]
            store.update_invoice(inv["id"], recovered_cents=paid)
            store.park_invoice(inv["id"], "paid")
            m = store.get_merchant(inv["merchant"])
            if m:
                import mailer
                mailer.notify_merchant(
                    m, f"Paid: invoice {inv['invoice_no']} — ${paid/100:,.2f}",
                    f"{inv['debtor_name']} paid invoice {inv['invoice_no']}. "
                    f"Outreach stopped automatically.")
    return {"ok": True}


@app.get("/paid/{inv_id}", response_class=HTMLResponse)
def paid(inv_id: str):
    return "<h2 style='font-family:system-ui;padding:3rem'>Payment received — thank you.</h2>"


@app.get("/dispute/{inv_id}", response_class=HTMLResponse)
def dispute(inv_id: str):
    """One-click hard stop, reachable from every email footer."""
    inv = store.get_invoice(inv_id)
    if inv:
        store.park_invoice(inv_id, "disputed")
        m = store.get_merchant(inv["merchant"])
        if m:
            import mailer
            mailer.notify_merchant(
                m, f"Disputed via link: invoice {inv['invoice_no']}",
                f"{inv['debtor_name']} clicked the dispute link. All outreach stopped.")
    return ("<h2 style='font-family:system-ui;padding:3rem'>Noted — we've stopped. "
            "The business will follow up directly.</h2>")


# ------------------------------------------------------------------- dashboard

@app.post("/decisions/{decision_id}/override")
def override(decision_id: str, note: str = Form(""), merchant: str = Form("")):
    store.override_decision(decision_id, note or "manual override")
    return RedirectResponse(f"/m/{merchant}", status_code=303)


@app.get("/m/{slug}", response_class=HTMLResponse)
def dashboard(request: Request, slug: str):
    m = store.get_merchant(slug)
    if not m:
        raise HTTPException(404, f"no merchant '{slug}'")

    invoices = store.invoices_for(slug)
    recovered = sum(i.get("recovered_cents", 0) for i in invoices)
    working = [i for i in invoices if i.get("status") in store.ACTIVE_STATUSES]
    stats = store.autonomy_stats(slug)

    paid = [i for i in invoices if i.get("status") == "paid"]
    days = []
    for i in paid:
        c, cr = i.get("last_contact_at"), i.get("created_at")
        if c and cr:
            days.append(max(0.0, (c - cr).total_seconds() / 86400.0))
    avg_days = round(sum(days) / len(days), 1) if days else 0.0

    return templates.TemplateResponse("dashboard.html", {
        "request": request,
        "m": m,
        "recovered": recovered / 100.0,
        "fee_earned": recovered / 100.0 * m.get("take_rate", 0.08),
        "working": len(working),
        "stats": stats,
        "avg_days": avg_days,
        "invoices": sorted(invoices, key=lambda r: r.get("created_at") or store.utcnow()),
        "decisions": store.recent_decisions(60, merchant=slug),
    })


@app.get("/", response_class=HTMLResponse)
def index():
    rows = "".join(
        f"<li><a href='/m/{d.id}'>{d.to_dict().get('name', d.id)}</a></li>"
        for d in store.db().collection("merchants").limit(50).stream()
    )
    return f"""<body style="font-family:system-ui;max-width:640px;margin:4rem auto">
    <h1>Ledgerhound</h1><p>AI receivables agent.</p><ul>{rows or "<li>No merchants yet.</li>"}</ul>
    <h3>Add merchant</h3>
    <form method="post" action="/merchants">
      <input name="slug" placeholder="acme-supply" required>
      <input name="name" placeholder="Acme Supply Co" required>
      <input name="contact_email" placeholder="owner@acme.com" required>
      <button>Create</button>
    </form></body>"""
