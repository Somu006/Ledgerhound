"""Central config. Everything comes from env so Cloud Run needs no code changes."""
import os
from pathlib import Path

# Load .env if present (local runs). Never overrides real env vars.
_env = Path(__file__).with_name(".env")
if _env.exists():
    for _line in _env.read_text().splitlines():
        _line = _line.strip()
        if _line and not _line.startswith("#") and "=" in _line:
            _k, _v = _line.split("=", 1)
            os.environ.setdefault(_k.strip(), _v.strip())

# LOCAL_MODE=1: in-memory store, Gemini via API key. No GCP account needed.
LOCAL_MODE = os.environ.get("LOCAL_MODE", "0") == "1"
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY", "")

PROJECT_ID = os.environ.get("GOOGLE_CLOUD_PROJECT", "")
LOCATION = os.environ.get("GOOGLE_CLOUD_LOCATION", "us-central1")

# Model tiers. Check for newer Gemini releases at build time and bump these --
# the competition explicitly rewards current Gemini capability.
MODEL_LOOP = os.environ.get("MODEL_LOOP", "gemini-3.7-flash")
# Reviewer + classifier: cheap, high-volume calls. Lite tier keeps quota headroom.
MODEL_LITE = os.environ.get("MODEL_LITE", "gemini-3.5-flash-lite")
MODEL_ESCALATION = os.environ.get("MODEL_ESCALATION", "gemini-3.1-pro-preview")

PROMPT_VERSION = "v1"
POLICY_VERSION = "v1"

RESEND_API_KEY = os.environ.get("RESEND_API_KEY", "")
MAIL_FROM = os.environ.get("MAIL_FROM", "billing@example.com")
MAIL_REPLY_TO = os.environ.get("MAIL_REPLY_TO", "reply@example.com")

STRIPE_API_KEY = os.environ.get("STRIPE_API_KEY", "")
STRIPE_WEBHOOK_SECRET = os.environ.get("STRIPE_WEBHOOK_SECRET", "")

BASE_URL = os.environ.get("BASE_URL", "http://localhost:8080")

# Kill switch: set to "1" and the agent logs decisions but sends nothing.
DRY_RUN = os.environ.get("DRY_RUN", "0") == "1"

DEFAULT_POLICY = {
    "max_contacts": 6,
    "min_hours_between": 72,
    "send_window": [9, 17],
    "min_plan_pct": 0.25,
    "max_plan_months": 3,
    "tone_ceiling": "firm",
}
