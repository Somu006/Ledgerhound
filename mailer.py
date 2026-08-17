"""Email out via Resend. Replies come back to /inbound through Resend's webhook."""
import httpx

import config


def _footer(inv: dict, merchant: dict) -> str:
    link = inv.get("stripe_link") or f"{config.BASE_URL}/pay/{inv['id']}"
    dispute = f"{config.BASE_URL}/dispute/{inv['id']}"
    return (
        f"\n\nPay invoice {inv['invoice_no']} securely: {link}"
        f"\n\n---\n"
        f"Sent on behalf of {merchant['name']} regarding invoice {inv['invoice_no']}. "
        f"If you believe this invoice is incorrect or already settled, tell us here "
        f"and all further messages stop immediately: {dispute}"
    )


def send(inv: dict, merchant: dict, subject: str, body: str) -> tuple[bool, str]:
    """Returns (sent, provider_id_or_reason)."""
    full = body.rstrip() + _footer(inv, merchant)

    if config.DRY_RUN or not config.RESEND_API_KEY:
        return False, "dry_run"

    try:
        r = httpx.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {config.RESEND_API_KEY}"},
            json={
                "from": f"{merchant['name']} via Ledgerhound <{config.MAIL_FROM}>",
                "to": [inv["debtor_email"]],
                "reply_to": config.MAIL_REPLY_TO,
                "subject": subject,
                "text": full,
                "headers": {"X-Invoice-Id": inv["id"]},
            },
            timeout=20.0,
        )
        if r.status_code >= 300:
            return False, f"resend_error:{r.status_code}:{r.text[:200]}"
        return True, r.json().get("id", "")
    except Exception as e:  # noqa: BLE001 -- never let a send failure kill the tick
        return False, f"exception:{e}"


def notify_merchant(merchant: dict, subject: str, body: str) -> None:
    if config.DRY_RUN or not config.RESEND_API_KEY:
        return
    try:
        httpx.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {config.RESEND_API_KEY}"},
            json={
                "from": f"Ledgerhound <{config.MAIL_FROM}>",
                "to": [merchant["contact_email"]],
                "subject": subject,
                "text": body,
            },
            timeout=20.0,
        )
    except Exception:  # noqa: BLE001
        pass
