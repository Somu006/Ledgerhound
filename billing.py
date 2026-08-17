"""Stripe. Payment Links only -- no Connect, no hosted checkout to build."""
import stripe

import config

stripe.api_key = config.STRIPE_API_KEY


def payment_link(merchant_name: str, invoice_no: str, amount_cents: int,
                 invoice_id: str) -> str:
    """One link per invoice. Metadata carries invoice_id back through the webhook."""
    if not config.STRIPE_API_KEY:
        return ""
    try:
        price = stripe.Price.create(
            unit_amount=amount_cents,
            currency="usd",
            product_data={"name": f"{merchant_name} — Invoice {invoice_no}"},
        )
        link = stripe.PaymentLink.create(
            line_items=[{"price": price.id, "quantity": 1}],
            metadata={"invoice_id": invoice_id},
            payment_intent_data={"metadata": {"invoice_id": invoice_id}},
            after_completion={
                "type": "redirect",
                "redirect": {"url": f"{config.BASE_URL}/paid/{invoice_id}"},
            },
        )
        return link.url
    except Exception:  # noqa: BLE001 -- an invoice without a link still gets chased
        return ""


def verify_webhook(payload: bytes, sig_header: str):
    """Returns the Stripe event, or None if the signature does not check out."""
    if not config.STRIPE_WEBHOOK_SECRET:
        return None
    try:
        return stripe.Webhook.construct_event(
            payload, sig_header, config.STRIPE_WEBHOOK_SECRET
        )
    except Exception:  # noqa: BLE001
        return None
