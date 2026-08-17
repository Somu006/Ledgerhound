# Ledgerhound

Autonomous B2B receivables agent. Gemini decides what to say to an overdue debtor,
when to say it, and when to stop; a deterministic guard can veto it; every call is
written to an append-only ledger.

Built for **Build with Gemini XPRIZE — Money & Financial Access**.

## Files

| File | What it is |
|---|---|
| `agent.py` | The loop: decide → guard → review → act → log. **The product.** |
| `guard.py` | Deterministic policy guard. Zero LLM calls. Vetoes are logged. |
| `gemini.py` | Three Gemini calls: outreach, reply classification, pre-send review. |
| `schemas.py` | Pydantic structured-output contracts. No parsing anywhere. |
| `store.py` | Firestore. Single-field queries only — no composite indexes to provision. |
| `main.py` | FastAPI: `/tick` `/inbound` `/ingest` `/stripe-webhook` `/m/{slug}`. |
| `templates/dashboard.html` | Four tiles + decision ledger + override button. |
| `deploy.sh` | Enable APIs, deploy to Cloud Run, create the Scheduler job. |

## The one invariant

A decision row is written for **every** Gemini call — taken or vetoed. The ledger is
never quieter than the agent. `autonomy_pct = 1 − overrides / total` is the headline
metric on the dashboard, and it is the AI-native-operations criterion in one number.

If you run out of time, cut dashboard styling. Never cut the ledger.

## Setup — the values you need to paste

Everything is env-driven. `cp .env.example .env`, then fill six things:

| Variable | Where it comes from |
|---|---|
| `GOOGLE_CLOUD_PROJECT` | GCP console, project selector |
| `RESEND_API_KEY` | resend.com → API Keys → Create |
| `MAIL_FROM` / `MAIL_REPLY_TO` | any address on a domain you've verified in Resend |
| `STRIPE_API_KEY` | dashboard.stripe.com → Developers → API keys |
| `STRIPE_WEBHOOK_SECRET` | filled *after* first deploy — see below |
| `BASE_URL` | filled automatically by `deploy.sh` |

Then:

```bash
gcloud auth login
gcloud auth application-default login
bash deploy.sh
```

Two things `deploy.sh` can't do for you, both one-click in the provider console:

1. **Resend** → Webhooks → inbound → `https://<your-url>/inbound`
2. **Stripe** → Developers → Webhooks → add endpoint `https://<your-url>/stripe-webhook`,
   event `checkout.session.completed`. Copy the signing secret into
   `STRIPE_WEBHOOK_SECRET`, redeploy.

## Run it locally first

```bash
pip install -r requirements.txt
uvicorn main:app --reload --port 8080
```

`DRY_RUN=1` is the default in `.env.example`. The full loop runs — Gemini decides, the
guard rules, the ledger fills — and **nothing is emailed**. Watch a few ticks, read the
drafts on the dashboard, then flip to `0`.

```bash
curl -X POST localhost:8080/tick
```

## First hour of operation

1. `POST /merchants` (form on `/`) — one merchant.
2. Upload their aged-receivables CSV on the dashboard. Target invoices **60–120 days
   overdue**; those either pay under real pressure within days, or never.
3. Charge the $99 platform fee at signup. That is booked, non-contingent revenue on day
   one, independent of whether collections land before the deadline.
4. Let the Scheduler run. Screenshot the ledger hourly — its growth *is* the evidence.

## Compliance posture

B2B invoices only, agent acting for a disclosed principal — outside FDCPA's consumer-debt
scope. Every email names the merchant and the invoice, and carries a one-click dispute
link that hard-stops the sequence. The classifier halts on `dispute`, `hostile`, or
`unsubscribe` before anything else runs. Have counsel confirm before scaling past the
hackathon.

## Demo video (under 3 min)

One real debtor reply → the classifier catching a dispute and auto-stopping → the
recovered-cash tile. Show the ledger scrolling. Don't narrate the architecture.
