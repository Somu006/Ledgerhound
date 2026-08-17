#!/usr/bin/env bash
# One-shot deploy. Run from the project root. Requires: gcloud auth already done.
set -euo pipefail

PROJECT="${GOOGLE_CLOUD_PROJECT:?set GOOGLE_CLOUD_PROJECT}"
REGION="${GOOGLE_CLOUD_LOCATION:-us-central1}"
SERVICE="ledgerhound"

echo "--> project $PROJECT / region $REGION"
gcloud config set project "$PROJECT"

echo "--> enabling APIs"
gcloud services enable \
  run.googleapis.com \
  firestore.googleapis.com \
  cloudscheduler.googleapis.com \
  aiplatform.googleapis.com \
  cloudbuild.googleapis.com

# Firestore in native mode. Harmless if it already exists.
gcloud firestore databases create --location="$REGION" 2>/dev/null || true

echo "--> deploying"
gcloud run deploy "$SERVICE" \
  --source . \
  --region "$REGION" \
  --allow-unauthenticated \
  --set-env-vars "$(grep -v '^#' .env | grep -v '^$' | paste -sd, -)"

URL=$(gcloud run services describe "$SERVICE" --region "$REGION" --format='value(status.url)')
echo "--> live at $URL"

# Point BASE_URL at the real URL now that we know it.
gcloud run services update "$SERVICE" --region "$REGION" \
  --update-env-vars "BASE_URL=$URL"

echo "--> scheduling the agent every 5 minutes"
gcloud scheduler jobs create http ledgerhound-tick \
  --location "$REGION" \
  --schedule "*/5 * * * *" \
  --uri "$URL/tick" \
  --http-method POST \
  2>/dev/null || \
gcloud scheduler jobs update http ledgerhound-tick \
  --location "$REGION" --schedule "*/5 * * * *" --uri "$URL/tick"

cat <<EOF

Done.

  Dashboard   $URL
  Tick now    curl -X POST $URL/tick

Still to wire by hand in each provider's console:
  Resend  -> inbound webhook  ->  $URL/inbound
  Stripe  -> webhook endpoint ->  $URL/stripe-webhook   (event: checkout.session.completed)
            then put the signing secret in STRIPE_WEBHOOK_SECRET and redeploy.
EOF
