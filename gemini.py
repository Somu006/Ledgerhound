"""Gemini on Vertex AI. Three calls: decide, classify, review.

Every call returns (parsed_object, meta) where meta carries latency and token
counts -- both go straight into the decision ledger.
"""
import hashlib
import json
import time
from typing import Any

from google import genai
from google.genai import types

import config
from schemas import Outreach, ReplyRead, Review

_client = None


def client() -> genai.Client:
    global _client
    if _client is None:
        if config.LOCAL_MODE or not config.PROJECT_ID:
            # Gemini Developer API -- same models, same structured output, no GCP.
            _client = genai.Client(api_key=config.GEMINI_API_KEY)
        else:
            _client = genai.Client(
                vertexai=True,
                project=config.PROJECT_ID,
                location=config.LOCATION,
            )
    return _client


def _call(model: str, system: str, prompt: str, schema, temperature: float = 0.4):
    t0 = time.time()
    cfg = types.GenerateContentConfig(
        system_instruction=system,
        response_mime_type="application/json",
        response_schema=schema,
        temperature=temperature,
    )
    # Free-tier keys rate-limit in bursts; back off briefly rather than drop the invoice.
    for attempt in range(4):
        try:
            resp = client().models.generate_content(model=model, contents=prompt, config=cfg)
            break
        except Exception as e:  # noqa: BLE001
            s = str(e)
            if "429" in s or "RESOURCE_EXHAUSTED" in s or "503" in s or "UNAVAILABLE" in s:
                time.sleep(4 * (attempt + 1))
                continue
            raise
    else:
        raise RuntimeError("gemini rate-limited after retries")
    latency_ms = int((time.time() - t0) * 1000)
    usage = getattr(resp, "usage_metadata", None)
    meta = {
        "model": model,
        "latency_ms": latency_ms,
        "input_tokens": getattr(usage, "prompt_token_count", 0) or 0,
        "output_tokens": getattr(usage, "candidates_token_count", 0) or 0,
        "input_digest": hashlib.sha256(prompt.encode()).hexdigest()[:16],
    }
    return resp.parsed, meta


def _dollars(cents: int) -> str:
    return f"${cents / 100:,.2f}"


def _history_block(messages: list[dict]) -> str:
    if not messages:
        return "(no correspondence yet -- this is first contact)"
    out = []
    for m in messages:
        who = "US" if m["direction"] == "out" else "DEBTOR"
        body = (m.get("body") or "")[:600]
        out.append(f"[{m['ts']:%Y-%m-%d}] {who}: {body}")
    return "\n\n".join(out)


# ------------------------------------------------------------------- 1. decide

COLLECTOR_SYSTEM = """You are a receivables specialist acting as the DISCLOSED AGENT of a small business, chasing a business-to-business invoice that is already past due.

You are writing to another business, not a consumer. Be direct, brief, and commercially literate. Your goal is to get the invoice paid, and failing that, to get a specific commitment with a date.

Hard rules, no exceptions:
- Never threaten legal action, attorneys, credit bureaus, collection agencies, or any consequence you are not certain the merchant will carry out.
- Never imply the debt is criminal or fraudulent.
- Never contact or reference third parties.
- Always identify the merchant by name and cite the invoice number.
- Escalate tone across the sequence, but stop at 'firm'. Firm means short, factual, and unambiguous about the overdue amount -- never hostile, sarcastic, or personal.
- If the debtor has raised any substantive objection to the amount or the work, choose action 'escalate_to_merchant'. Do not argue the merits.
- Keep the body under 120 words. Short emails get paid; long emails get ignored.
- Do not include a payment link or any URL. The system appends the payment link.
- Do not invent facts about the goods or services delivered.

Choose 'wait' when the debtor has made a credible promise whose date has not yet passed.
Choose 'stop' when the debtor has paid, or contact would clearly be counterproductive.
"""


def decide_outreach(inv: dict, merchant: dict, messages: list[dict]):
    days_overdue = inv.get("days_overdue", 0)
    promise = inv.get("promise")
    prompt = f"""MERCHANT (your client): {merchant['name']}

INVOICE
  Number:        {inv['invoice_no']}
  Debtor:        {inv['debtor_name']} <{inv['debtor_email']}>
  Amount due:    {_dollars(inv['amount_cents'])}
  Days overdue:  {days_overdue}
  Status:        {inv['status']}
  Contacts sent: {inv.get('contact_count', 0)} of {merchant['policy']['max_contacts']} allowed
  Outstanding promise: {json.dumps(promise, default=str) if promise else "none"}

POLICY ENVELOPE
  Tone ceiling:          {merchant['policy']['tone_ceiling']}
  Max payment plan:      {merchant['policy']['max_plan_months']} months
  Min first payment:     {int(merchant['policy']['min_plan_pct'] * 100)}% of balance

CORRESPONDENCE SO FAR
{_history_block(messages)}

Decide the single next action for this invoice right now."""
    return _call(config.MODEL_LOOP, COLLECTOR_SYSTEM, prompt, Outreach, temperature=0.5)


# ----------------------------------------------------------------- 2. classify

READER_SYSTEM = """You read replies from businesses that owe money and classify them accurately. Be conservative: when a reply is ambiguous between 'dispute' and anything else, choose 'dispute'. A wrongly-continued sequence against a genuine dispute is the worst outcome in this system.

'promise_to_pay' requires a stated intent to pay; extract the date and amount if given.
'partial_offer' means they propose paying less, or in installments.
'already_paid' means they claim payment was sent or made.
'hostile' means abusive or a demand to stop contact without a payment commitment.
'unsubscribe' means an explicit request to stop emailing."""


def classify_reply(inv: dict, reply_body: str):
    prompt = f"""INVOICE {inv['invoice_no']} -- {_dollars(inv['amount_cents'])} owed by {inv['debtor_name']}.

REPLY RECEIVED:
\"\"\"
{reply_body[:4000]}
\"\"\"

Classify this reply."""
    return _call(config.MODEL_LITE, READER_SYSTEM, prompt, ReplyRead, temperature=0.1)


# ------------------------------------------------------------------- 3. review

REVIEWER_SYSTEM = """You are a compliance reviewer. You read one drafted collection email and decide whether it may be sent. You are adversarial and you default to rejecting anything borderline.

Reject if the draft:
- threatens legal action, attorneys, credit reporting, collection agencies, or any unstated consequence
- implies criminality or fraud
- is hostile, sarcastic, demeaning, or personal
- exceeds the stated tone ceiling
- references outside third parties such as attorneys, collection agencies, credit bureaus, regulators, or the debtor's other customers or suppliers (mentioning the debtor's own accounts-payable or finance staff is fine)
- contains a URL
- states facts about the delivered goods or services that are not in the invoice record
- fails to name the merchant or the invoice number

Approve otherwise. Set 'violation' to a short rule name when rejecting."""


def review_draft(decision, merchant: dict):
    tone = getattr(decision.tone, "value", decision.tone)
    prompt = f"""TONE CEILING: {merchant['policy']['tone_ceiling']}
MERCHANT NAME THAT MUST APPEAR: {merchant['name']}
DRAFT TONE SELF-REPORTED AS: {tone}

SUBJECT: {decision.subject}

BODY:
\"\"\"
{decision.body}
\"\"\"

May this be sent?"""
    return _call(config.MODEL_LITE, REVIEWER_SYSTEM, prompt, Review, temperature=0.0)
