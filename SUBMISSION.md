# Devpost submission copy — Ledgerhound

> **Numbers in `[[ ]]` are placeholders. Fill them with real figures from Stripe and
> Firestore before submitting. Do not estimate, round up, or project — a fabricated
> revenue number on a judged competition entry is fraud, and the rules require
> documentation that would contradict it.**

---

## Project name
Ledgerhound

## Elevator pitch (200 char limit)
An AI agent that chases overdue B2B invoices for small businesses — it decides what to
say, when to escalate, and when to stop. We charge a cut of the cash it recovers.

## Category
Money & Financial Access

---

## Inspiration

Unpaid invoices are one of the most common ways a healthy small business dies. The work
was delivered, the money was earned, and it simply never arrives — and chasing it is the
task every owner postpones, because it's awkward, repetitive, and easy to do badly.
Collections agencies want 25–50% and treat the customer relationship as disposable.
Most owners just write the invoice off.

We wanted to find out whether an AI could do the part humans avoid: follow up on a
schedule, stay professional at contact number five, and know exactly when to stop.

## What it does

Ledgerhound takes a small business's aged-receivables export and works each overdue
invoice autonomously.

For every invoice, on every cycle, Gemini decides the next action — send, wait, offer a
payment plan, escalate to the owner, or stop — then drafts the message. It reads every
reply and classifies intent: promise to pay, dispute, partial offer, already paid,
hostile, unsubscribe. A promise reschedules the follow-up past the promised date. A
dispute halts the sequence immediately and hands the invoice back to the owner.

Every email carries a Stripe payment link, so paying is one click. When Stripe fires the
webhook, outreach stops automatically.

We charge a $99/month platform fee plus [[X]]% of cash recovered.

## How we built it

One Cloud Run service holding the API, the agent, and the dashboard. Firestore for
state. Cloud Scheduler drives the loop every five minutes.

The agent is three Gemini calls on Vertex AI, all using structured output against
Pydantic schemas — so there is no parsing layer anywhere in the system:

1. **Decide** — full invoice state, correspondence history, and the merchant's policy
   envelope go in; a typed action comes out.
2. **Classify** — inbound replies to a seven-way intent enum with extracted amounts and
   dates.
3. **Review** — an adversarial pre-send check that reads the drafted email against the
   policy and can reject it. AI checking AI, both calls logged.

Between the model and the outside world sits a deterministic policy guard written in
plain Python with zero LLM calls: contact caps, minimum interval, quiet hours and
weekends in the debtor's timezone, payment-plan limits, a tone ceiling, and a
banned-claims regex covering legal threats and credit-bureau references. The model
proposes; the guard disposes.

## The decision ledger

Every Gemini call writes an append-only row: the model, prompt and policy version, the
structured output, the reasoning, the confidence, the guard's verdict, latency, and
tokens. Nothing is ever deleted.

The invariant we held to: **the ledger is never quieter than the agent.** A vetoed action
is logged exactly as loudly as a taken one, so the record shows the agent being
overruled by its own safety layer — [[N]] guard vetoes and [[N]] reviewer rejections
across [[N]] total decisions.

The dashboard's headline number falls straight out of it: **[[N]]% of actions taken with
no human in the loop.** Every row has an Override button, which is what makes that
percentage mean something — the owner *could* intervene on any decision, and mostly
doesn't.

## Challenges we ran into

Getting the stop conditions right mattered more than getting the persuasion right. An
agent that recovers slightly less money is fine; an agent that keeps pressing someone
with a legitimate dispute destroys the merchant's customer relationship and our
credibility at once. So the classifier is deliberately biased toward `dispute` on
ambiguity, and disputes hard-stop before any other logic runs.

The second was resisting the urge to let the model own the guardrails. Tone caps and
contact limits live in code, not in the prompt, because a prompt is a request and a
regex is a rule.

## Accomplishments we're proud of

Real invoices, real debtors, real cash. [[$X]] recovered for [[N]] small businesses in
[[N]] days, at [[N]]% autonomy. The dispute path fired [[N]] times and stopped cleanly
every time.

## What we learned

Autonomy is only legible if you instrument it. We built the decision ledger before the
first Gemini call, and that ordering turned out to be the most important decision in the
project — it's the difference between claiming the AI runs the business and being able
to show it, row by row.

## What's next

Voice follow-up for the final contact in a sequence. Direct QuickBooks and Xero sync to
replace CSV upload. Stripe Connect so merchant payouts settle automatically instead of
by manual transfer. And a learned per-debtor model of what actually gets that specific
business to pay — the signal is already sitting in the ledger.

---

## Built with

`google-gemini` · `vertex-ai` · `google-cloud-run` · `firestore` · `cloud-scheduler` ·
`python` · `fastapi` · `pydantic` · `stripe` · `resend`

---

## Required evidence — gather before submitting

| Requirement | Where it comes from | Status |
|---|---|---|
| Code repository | push this directory to GitHub, public or shared privately | [[ ]] |
| Demo video, under 3 min | real reply → dispute auto-stop → recovered-cash tile | [[ ]] |
| Proof of real users | merchant list + signed-up dates | [[ ]] |
| Revenue by month | Stripe → Reports → export | [[ ]] |
| Expenses | GCP billing + Resend + Stripe fees | [[ ]] |
| Marketing spend | actual spend, or state zero | [[ ]] |
| Evidence of production operation | Cloud Run URL + decision ledger screenshots | [[ ]] |
