# Ledgerhound — build prompt

Paste everything below the line into a coding agent. It is self-contained.

---

Build **Ledgerhound**: an autonomous agent that chases overdue B2B invoices on behalf of
small businesses. It decides what to say, when to say it, and when to stop; it negotiates
payment plans inside a fixed policy envelope; and it bills a percentage of cash actually
recovered.

Ship it as **one Cloud Run service** deployed with `gcloud run deploy --source .`. No
Dockerfile, no VPC, no Terraform, no queue infrastructure.

## Non-negotiable invariant

**The ledger is never quieter than the agent.** Every Gemini call writes an append-only
`decisions` row, whether or not the resulting action was taken. A vetoed action is logged
exactly as loudly as a taken one. Write the `log_decision` path *before* the first Gemini
call — not after. If you run out of time, cut dashboard styling; never cut the ledger.

## Stack

| Layer | Choice |
|---|---|
| Runtime | Cloud Run, single service, `--source .` |
| Framework | FastAPI + Jinja2 (API, agent, and dashboard in one process) |
| State | Firestore native mode |
| Model access | Vertex AI via the `google-genai` SDK, `GOOGLE_GENAI_USE_VERTEXAI=true` |
| Loop model | Gemini Flash (latest available tier) |
| Escalation model | Gemini Pro (latest available tier), disputes and plans only |
| Scheduling | Cloud Scheduler → `POST /tick` every 5 min, OIDC-authenticated |
| Email | Resend — outbound send plus inbound-reply webhook |
| Payments | Stripe Payment Links (no Connect, no custom checkout) |

Check for a newer Gemini model at build time and use the latest Flash and Pro tiers
available.

Also implement a `LOCAL_MODE` flag that swaps Firestore for an in-memory store, and a
`DRY_RUN` flag that skips real email sends, so the whole loop is runnable offline.

## Scope — deliberately cut

Do not build: QuickBooks/Xero OAuth (use CSV upload), Stripe Connect (debtors pay into
the platform account; merchant payouts are manual), SMS or voice (email only), auth or
login (merchant identified by URL slug at `/m/{slug}`), any queue or worker infra.

## Data model (Firestore)

```
merchants/{slug}
  name, contact_email, timezone, take_rate, platform_fee_cents
  policy: { max_contacts, min_hours_between, send_window: [start_hour, end_hour],
            min_plan_pct, max_plan_months, tone_ceiling }

invoices/{id}
  merchant, debtor_name, debtor_email, amount_cents, invoice_no,
  issued_at, due_at, days_overdue,
  status: open | contacted | promised | plan | paid | disputed | stopped,
  contact_count, last_contact_at, next_action_at,
  promise: { amount_cents, date }, stripe_link, recovered_cents

messages/{id}
  invoice, direction: out | in, subject, body, ts, provider_id

decisions/{id}                       ← append-only, never deleted
  invoice, merchant, ts,
  kind: outreach | classify | review | plan | escalate,
  model, prompt_version, policy_version,
  input_digest, output (the structured action),
  reasoning, confidence,
  guard_verdict: "allow" | "veto:<rule>" | "halt:<intent>",
  human_override: bool, override_note,
  latency_ms, input_tokens, output_tokens
```

## Endpoints

- `POST /ingest` — CSV of aged receivables → create invoices, create one Stripe Payment
  Link per invoice with `metadata.invoice_id`
- `POST /tick` — the agent loop (below)
- `POST /inbound` — Resend reply webhook → classify and change course
- `POST /stripe-webhook` — on `checkout.session.completed`, mark paid, set
  `recovered_cents`, halt outreach, notify merchant
- `GET /m/{slug}` — server-rendered merchant dashboard
- `POST /m/{slug}/override/{decision_id}` — human override, sets `human_override`

## The loop (`/tick`)

Select invoices where `next_action_at <= now` and `status in (open, contacted, promised,
plan)`. For each, in order:

1. **Decide** — Gemini Flash with `response_schema`, given full invoice state, the last
   10 messages, and the merchant's policy envelope.
2. **Guard** — deterministic `policy_guard()`, plain Python, zero LLM calls.
3. **Review** — if the guard allows, one Gemini call reads the drafted email against the
   policy and returns `{approved: bool, violation: str, note: str}`. A rejection becomes
   a veto. Log this call as its own `kind: "review"` decision row.
4. **Act** — send via Resend, increment `contact_count`, set `last_contact_at`, schedule
   `next_action_at = now + next_action_days`.
5. **Log** — always write the outreach decision row, allowed or vetoed.

Rules that matter:

- A vetoed invoice must always move — either parked into a terminal status, or given a
  concrete `retry_at`. Never leave an invoice hot and re-decided every tick.
- A send failure must not burn a contact; retry shortly instead.
- One bad invoice must never stall the tick — catch per-invoice, back off, continue.
- Escalations, prohibited-claim vetoes, and reviewer rejections email the merchant.

### Outreach schema

```json
{
  "action": "send | wait | escalate_to_merchant | stop",
  "channel": "email",
  "subject": "string",
  "body": "string",
  "tone": "warm | neutral | firm",
  "next_action_days": "integer 1-14",
  "offer_plan": { "months": "int", "first_payment_pct": "number" },
  "reasoning": "one paragraph",
  "confidence": "number 0-1"
}
```

## Policy guard — code, not prompt

Tone caps and contact limits live in Python, because a prompt is a request and a regex is
a rule. The model proposes; the guard disposes.

```python
def policy_guard(d, inv, p, tz) -> Verdict:
    if inv.status in ("disputed", "stopped", "paid"): return veto("terminal_status")
    if inv.contact_count >= p.max_contacts:           return veto("contact_cap")
    if hours_since(inv.last_contact_at) < p.min_hours_between:
                                                     return veto("min_interval")
    if not in_window(now_in(tz), p.send_window):      return veto("quiet_hours")
    if d.offer_plan and d.offer_plan.months > p.max_plan_months:
                                                     return veto("plan_too_long")
    if BANNED.search(d.body):                         return veto("prohibited_claim")
    return allow()

BANNED = re.compile(r"legal action|lawsuit|attorney|credit bureau|collections agency"
                    r"|garnish|police|fraud", re.I)
```

Quiet hours and weekends are evaluated in the **debtor's** timezone.

## Inbound classification (`/inbound`)

Gemini Flash with a structured schema returning:

```
intent: promise_to_pay | dispute | partial_offer | question
      | already_paid | hostile | unsubscribe
extracted: { promised_amount_cents, promised_date, dispute_reason }
summary, confidence
```

Routing:

- `dispute` → status `disputed`, **hard stop before any other logic runs**, email merchant
- `hostile | unsubscribe` → status `stopped`, hard stop, email merchant
- `already_paid` → stop, email merchant to confirm
- `promise_to_pay` → status `promised`, reschedule `next_action_at` to one day *past* the
  promised date
- `partial_offer` → status `plan`, revisit shortly
- `question` → revisit shortly

Bias the classifier toward `dispute` on ambiguity. An agent that recovers slightly less is
fine; an agent that keeps pressing someone with a legitimate dispute destroys the
merchant's customer relationship. Stop conditions matter more than persuasion quality.

## Dashboard (`GET /m/{slug}`)

Four tiles across the top, then a live decision feed:

```
$ RECOVERED    INVOICES WORKING    AUTONOMY    AVG DAYS TO CASH
```

`autonomy = 1 - (decisions with human_override) / (total decisions)`

Each feed row: timestamp · invoice · action · one-line reasoning · `ALLOW` / `VETO:rule` /
`HALT:intent`, plus an **Override** button. The override button is what makes the autonomy
figure mean something — the human *could* intervene on any decision and mostly doesn't.

## Money path

1. Create a Stripe Payment Link per invoice at ingest.
2. Every agent email embeds it — one click, card or ACH, no login.
3. `checkout.session.completed` → mark paid, halt outreach, notify merchant.
4. Revenue = `$99/mo platform fee` (non-contingent, charged at signup) + `take_rate ×
   recovered_cents`.

## Compliance posture

B2B invoices only, acting as the merchant's disclosed agent — outside FDCPA's consumer-debt
scope. Every email carries the merchant's name, the invoice number, and a one-click dispute
link. Note in the README that counsel should confirm before scaling past a hackathon.

## Build order

1. GCP project; enable Run, Firestore, Scheduler, Vertex AI; Firestore native mode; deploy
   hello-world to prove the pipe.
2. Collections + `/ingest` + Stripe links + seed data.
3. **The loop** — `/tick`, structured output, `policy_guard`, `log_decision`. This is the
   product; protect this block.
4. Resend send + `/inbound` + `/stripe-webhook`.
5. Dashboard tiles + decision feed + override.
6. Cloud Scheduler every 5 min, deploy, fire the first real send.
