#!/usr/bin/env bash
# One-time production setup for RAG as a service.
# Requires: gcloud auth as a project owner.
# Secret values come from env vars and are never printed:
#   RAG_DB_PASSWORD, RAG_ADMIN_KEY, RAG_XTTRIBUTE_API_KEY, OPENAI_API_KEY
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PROJECT="${GCP_PROJECT:-xttribute}"
REGION="${GCP_REGION:-us-central1}"
SERVICE="${CLOUD_RUN_SERVICE:-xtt-rag}"
SA_NAME="${RUNTIME_SA_NAME:-xtt-rag}"
SA="${SA_NAME}@${PROJECT}.iam.gserviceaccount.com"
DEPLOY_SA="${GCP_DEPLOY_SA:-xtt-deploy@${PROJECT}.iam.gserviceaccount.com}"
INSTANCE="${CLOUD_SQL_INSTANCE:-xtt-pg-prod}"
BUCKET="${GCS_BUCKET:-xtt-rag-prod}"
DB_USER="${RAG_DB_USER:-xtt_rag}"

upsert_secret() {
  local name="$1"
  local value="$2"
  if ! gcloud secrets describe "$name" --project="$PROJECT" >/dev/null 2>&1; then
    printf '%s' "$value" | gcloud secrets create "$name" --project="$PROJECT" --data-file=-
  else
    printf '%s' "$value" | gcloud secrets versions add "$name" --project="$PROJECT" --data-file=-
  fi
  gcloud secrets add-iam-policy-binding "$name" \
    --project="$PROJECT" \
    --member="serviceAccount:${SA}" \
    --role=roles/secretmanager.secretAccessor \
    --quiet >/dev/null
}

echo "=== runtime SA ==="
if ! gcloud iam service-accounts describe "$SA" --project="$PROJECT" >/dev/null 2>&1; then
  gcloud iam service-accounts create "$SA_NAME" --project="$PROJECT" --display-name='Xttribute RAG runtime'
fi
gcloud projects add-iam-policy-binding "$PROJECT" --member="serviceAccount:$SA" --role=roles/cloudsql.client --quiet >/dev/null
gcloud projects add-iam-policy-binding "$PROJECT" --member="serviceAccount:$SA" --role=roles/secretmanager.secretAccessor --quiet >/dev/null
gcloud iam service-accounts add-iam-policy-binding "$SA" \
  --project="$PROJECT" \
  --member="serviceAccount:${DEPLOY_SA}" \
  --role=roles/iam.serviceAccountUser \
  --quiet >/dev/null

echo "=== GCS bucket ==="
if ! gcloud storage buckets describe "gs://${BUCKET}" --project="$PROJECT" >/dev/null 2>&1; then
  gcloud storage buckets create "gs://${BUCKET}" --project="$PROJECT" --location="$REGION" --uniform-bucket-level-access
fi
gcloud storage buckets add-iam-policy-binding "gs://${BUCKET}" \
  --member="serviceAccount:$SA" \
  --role=roles/storage.objectAdmin >/dev/null

echo "=== copy VPC from xtt-identity ==="
IDENTITY_JSON="$(mktemp)"
gcloud run services describe xtt-identity --project="$PROJECT" --region="$REGION" --format=json > "$IDENTITY_JSON"
NETWORK="$(python3 - "$IDENTITY_JSON" <<'PY'
import json, sys
svc=json.load(open(sys.argv[1]))
ann=svc["spec"]["template"].get("metadata",{}).get("annotations",{})
iface=ann.get("run.googleapis.com/network-interfaces")
if iface:
    print(json.loads(iface)[0].get("network",""))
else:
    print(ann.get("run.googleapis.com/network",""))
PY
)"
SUBNET="$(python3 - "$IDENTITY_JSON" <<'PY'
import json, sys
svc=json.load(open(sys.argv[1]))
ann=svc["spec"]["template"].get("metadata",{}).get("annotations",{})
iface=ann.get("run.googleapis.com/network-interfaces")
if iface:
    print(json.loads(iface)[0].get("subnetwork",""))
else:
    print("")
PY
)"
rm -f "$IDENTITY_JSON"

echo "=== Cloud SQL database rag ==="
if ! gcloud sql databases describe rag --instance="$INSTANCE" --project="$PROJECT" >/dev/null 2>&1; then
  gcloud sql databases create rag --instance="$INSTANCE" --project="$PROJECT"
fi

if [[ -n "${RAG_DB_PASSWORD:-}" ]]; then
  if gcloud sql users list --instance="$INSTANCE" --project="$PROJECT" --format='value(name)' | grep -qx "$DB_USER"; then
    gcloud sql users set-password "$DB_USER" --instance="$INSTANCE" --project="$PROJECT" --password="$RAG_DB_PASSWORD"
  else
    gcloud sql users create "$DB_USER" --instance="$INSTANCE" --project="$PROJECT" --password="$RAG_DB_PASSWORD"
  fi
fi

PRIVATE_IP="$(gcloud sql instances describe "$INSTANCE" --project="$PROJECT" --format='value(ipAddresses.filter(type:PRIVATE).extract(ipAddress).flatten())')"
if [[ -n "${RAG_DB_PASSWORD:-}" && -n "$PRIVATE_IP" ]]; then
  upsert_secret rag-database-url "postgresql://${DB_USER}:${RAG_DB_PASSWORD}@${PRIVATE_IP}:5432/rag"
fi
if [[ -n "${RAG_ADMIN_KEY:-}" ]]; then
  upsert_secret rag-admin-key "$RAG_ADMIN_KEY"
fi
if [[ -n "${RAG_XTTRIBUTE_API_KEY:-}" ]]; then
  upsert_secret rag-xttribute-api-key "$RAG_XTTRIBUTE_API_KEY"
fi
if [[ -n "${OPENAI_API_KEY:-}" ]]; then
  upsert_secret openai-api-key "$OPENAI_API_KEY"
fi

echo "=== required secrets ==="
for SECRET in rag-database-url rag-admin-key openai-api-key; do
  if ! gcloud secrets describe "$SECRET" --project="$PROJECT" >/dev/null 2>&1; then
    echo "Missing secret $SECRET. Re-run with RAG_DB_PASSWORD, RAG_ADMIN_KEY, and OPENAI_API_KEY set." >&2
    exit 1
  fi
done

echo "NETWORK=${NETWORK} SUBNET=${SUBNET} SA=${SA} PRIVATE_IP=${PRIVATE_IP}"
echo "Apply CREATE EXTENSION vector on database rag as a Cloud SQL admin before the first migrate."
echo "Then build/push the image and create Cloud Run ${SERVICE}, or push main and run Deploy RAG (prod)."
echo "This script does not print secret values."
