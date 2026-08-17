# Ledgerhound — AI Receivables Agent

**Build with Gemini XPRIZE — Money & Financial Access**

An autonomous agent that chases overdue B2B invoices on behalf of small businesses:
it decides *what to say, when to say it, and when to stop*, negotiates payment plans
inside a policy envelope, and takes a percentage of cash actually recovered.

The three rubric criteria map to three artifacts:

| Criterion | Artifact |
|---|---|
| Business viability | Stripe: recovered cash + platform fees, by month |
| AI-native operations | `decisions` collection — every autonomous call, logged, with override rate |
| Category impact | Dollars returned to SMBs that had written the invoice off |

---

## 1. Scope discipline (what makes this 1 hour, not 8)

Cut, deliberately:

- **No QuickBooks/Xero OAuth.** CSV upload. OAuth alone is 2+ hours and scores zero points.
- **No Stripe Connect.** Debtors pay into *your* Stripe via a payment link; merchant payouts are a manual transfer. Connect onboarding is a day.
- **No SMS/voice.** Email only. Adding Twilio is 20 min you don't have; email carries the whole demo.
- **No auth/login.** Magic-link-free: merchant is identified by a URL slug. `/m/acme-supply`.
- **No queue infra.** Cloud Scheduler → one `/tick` endpoint → loop over due invoices.
- **One Cloud Run service.** API + agent + dashboard in a single container.

What survives the cut is exactly the part that scores: the decision loop, the guardrails, and the ledger.

---

## 2. Topology

```
                      ┌──────────────────────────────┐
  Cloud Scheduler ───▶│                              │
  (every 5 min)       │      Cloud Run (1 service)   │
                      │  ┌────────────────────────┐  │
  Resend inbound ────▶│  │ FastAPI                │  │──▶ Vertex AI
  webhook (replies)   │  │  /tick   /inbound      │  │    Gemini Flash  (loop)
                      │  │  /ingest /stripe-hook  │  │    Gemini Pro    (disputes)
  Stripe webhook ────▶│  │  /m/{slug} dashboard   │  │
  (payment made)      │  └────────────────────────┘  │──▶ Resend (send email)
                      └──────────────┬───────────────┘
  Merchant browser ──▶               │
                                     ▼
                              Firestore (native)
                     merchants · invoices · messages · decisions
```

Everything is one `gcloud run deploy --source .`. No VPC, no load balancer, no Terraform.

---

## 3. Data model (Firestore)

```
merchants/{slug}
  name, contact_email, timezone, take_rate (0.08), platform_fee_cents
  policy: { max_contacts: 6, min_hours_between: 72, send_window: [9,17],
            min_plan_pct: 0.25, max_plan_months: 3, tone_ceiling: "firm" }

invoices/{id}
  merchant, debtor_name, debtor_email, amount_cents, invoice_no,
  issued_at, due_at, days_overdue,
  status: open | contacted | promised | plan | paid | disputed | stopped
  contact_count, last_contact_at, next_action_at, promise: {amount, date}
  stripe_link, recovered_cents

messages/{id}
  invoice, direction: out|in, subject, body, ts, provider_id

decisions/{id}          ← THE SCORING ARTIFACT
  invoice, ts, kind: outreach|classify|plan|escalate
  model, prompt_version, policy_version
  input_digest           (invoice state + history summary)
  output                 (the structured action)
  reasoning, confidence
  guard_verdict: allow | veto:<rule>
  human_override: bool, override_note
  latency_ms, input_tokens, output_tokens
```

`decisions` is append-only and never deleted. The dashboard's headline number —
**"% of actions taken with no human in the loop"** — is a single query over it.

---

## 4. The agent loop

`/tick` (Cloud Scheduler, OIDC-authenticated, every 5 min):

```
due = invoices where next_action_at <= now
      and status in (open, contacted, promised, plan)

for inv in due:
    ctx      = build_context(inv, last 10 messages, merchant.policy)
    decision = gemini_flash(ctx, response_schema=OUTREACH_SCHEMA)   # ① decide
    verdict  = policy_guard(decision, inv, merchant.policy)         # ② veto in code
    log_decision(inv, decision, verdict)                            # ③ always log
    if verdict.allow:
        send_email(inv, decision.subject, decision.body + pay_link) # ④ act
        inv.contact_count += 1
        inv.next_action_at = now + decision.next_action_days
```

**Structured output schema** (Gemini `response_schema`, so no parsing):

```json
{
  "action": "send | wait | escalate_to_merchant | stop",
  "channel": "email",
  "subject": "string",
  "body": "string",
  "tone": "warm | neutral | firm",
  "next_action_days": "integer 1-14",
  "offer_plan": { "months": "int", "first_payment_pct": "number" },
  "reasoning": "string, one paragraph",
  "confidence": "number 0-1"
}
```

**Inbound** (`/inbound`, Resend reply webhook) — the second decision point:

```
classification = gemini_flash(reply_body, schema=REPLY_SCHEMA)
  → intent: promise_to_pay | dispute | partial_offer | question
            | already_paid | hostile | unsubscribe
  → extracted: {promised_amount, promised_date, dispute_reason}
```

`dispute | hostile | unsubscribe` → status flips, all outreach halts, merchant is
emailed. That auto-stop is the trust story; put it in the demo video.

---

## 5. Policy guard — deterministic code, not the model

The model proposes; **`policy_guard()` disposes.** It is plain Python with zero LLM
calls, and its vetoes are logged as decisions so the ledger shows the AI being
overruled by its own safety layer.

```python
def policy_guard(d, inv, p) -> Verdict:
    if inv.status in ("disputed", "stopped", "paid"): return veto("terminal_status")
    if inv.contact_count >= p.max_contacts:           return veto("contact_cap")
    if hours_since(inv.last_contact_at) < p.min_hours_between:
                                                      return veto("min_interval")
    if not in_window(now_tz(p), p.send_window):       return veto("quiet_hours")
    if d.offer_plan and d.offer_plan.months > p.max_plan_months:
                                                      return veto("plan_too_long")
    if BANNED.search(d.body):                         return veto("prohibited_claim")
    return allow()

BANNED = re.compile(r"legal action|lawsuit|attorney|credit bureau|collections agency"
                    r"|garnish|police|fraud", re.I)
```

Plus a **pre-send reviewer**: one cheap Gemini call that reads the drafted email
against the policy text and returns `{approved: bool, violation: str}`. AI reviewing
AI, both calls logged. Reviewers notice this.

**Compliance posture:** B2B invoices only, acting as the merchant's disclosed agent —
this stays outside FDCPA's consumer-debt scope. Every email carries the merchant's
name, the invoice number, and a one-click dispute link. Have counsel confirm before
you scale past the hackathon.

---

## 6. Money path

1. On ingest, create a **Stripe Payment Link** per invoice (`amount`, metadata `{invoice_id}`).
2. Every agent email embeds that link. One click, card or ACH, no login.
3. `/stripe-webhook` on `checkout.session.completed` → mark `paid`, set
   `recovered_cents`, halt outreach, notify merchant.
4. Revenue = `platform_fee` ($99/mo, non-contingent, charged at signup) + `take_rate ×
   recovered`. The platform fee exists so you have booked revenue on day one even if
   collections land after the deadline.

**Target the right invoices:** 60–120 days overdue. Those either pay under real
pressure within days or never — which is the only cycle that fits the competition
window.

---

## 7. Dashboard (`/m/{slug}`) — server-rendered, one file

Four numbers across the top, then a live decision feed:

```
  $ RECOVERED     INVOICES WORKING     AUTONOMY        AVG DAYS TO CASH
    $42,180             87              94.2%                6.1
```

Autonomy = `1 - (decisions with human_override) / (total decisions)`.

The feed shows each decision as: timestamp · invoice · action · one-line reasoning ·
`ALLOW`/`VETO:rule`. Every row has an **Override** button, which is what makes the
94.2% credible rather than decorative — the human *could* intervene and mostly doesn't.

---

## 8. Stack

| Layer | Choice | Why |
|---|---|---|
| Runtime | Cloud Run, `--source .` | One command, no Dockerfile needed |
| Framework | FastAPI + Jinja2 | Endpoints and dashboard in one process |
| State | Firestore (native mode) | Zero schema setup, real-time reads |
| Model | Vertex AI, `google-genai` SDK | `GOOGLE_GENAI_USE_VERTEXAI=true` — satisfies "Google Cloud products" with one env var |
| Loop model | Gemini Flash | Cheap, fast, structured output |
| Dispute/plan model | Gemini Pro | Escalations only — higher stakes, low volume |
| Scheduling | Cloud Scheduler → `/tick` | 3 lines of gcloud vs. an hour of Cloud Tasks |
| Email | Resend | Send + inbound-reply webhook, ~5 min to wire |
| Payments | Stripe Payment Links | No Connect, no checkout UI to build |

> Check for a newer Gemini model at build time and use the latest available Flash and
> Pro tiers — the competition explicitly rewards current Gemini capability.

---

## 9. The hour

| Min | Do |
|---|---|
| 0–8 | `gcloud` project, enable Run/Firestore/Scheduler/AI Platform, Firestore native mode, deploy a hello-world to prove the pipe |
| 8–20 | Firestore collections + `POST /ingest` (CSV → invoices + Stripe links) + seed 20 real overdue invoices |
| 20–35 | **The loop.** `/tick`, Gemini structured output, `policy_guard`, `log_decision`. This is the product — protect this block |
| 35–45 | Resend send + `/inbound` reply classifier + `/stripe-webhook` |
| 45–55 | `/m/{slug}` dashboard: four tiles + decision feed + override button |
| 55–60 | Cloud Scheduler every 5 min, deploy, **fire the first real send** |

Build order rule: `decisions` logging goes in *before* the first Gemini call, not
after. If you run out of time anywhere, cut the dashboard's styling — never the ledger.

---

## 10. First 24 hours after the build

- Onboard 3–5 merchants you already know. Ask for their aged-receivables export.
- Charge the $99 platform fee immediately — booked revenue, cleanly in Stripe.
- Let the agent run. Screenshot the decision feed hourly; the growth of that ledger
  *is* the AI-native-operations evidence.
- Demo video: one real reply from a real debtor, the classifier catching a dispute and
  auto-stopping, then the recovered-cash tile. Under 3 minutes, no narration of
  architecture.
