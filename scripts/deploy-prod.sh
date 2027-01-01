#!/usr/bin/env bash
# Break-glass: build + push RAG image, migrate, then update Cloud Run.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PROJECT="${GCP_PROJECT:-xttribute}"
REGION="${GCP_REGION:-us-central1}"
SERVICE="${CLOUD_RUN_SERVICE:-xtt-rag}"
SA="${RUNTIME_SA:-xtt-rag@${PROJECT}.iam.gserviceaccount.com}"
IMAGE_REPO="${REGION}-docker.pkg.dev/${PROJECT}/xtt/rag"
TAG="${IMAGE_TAG:-$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || date +%Y%m%d%H%M%S)}"
IMAGE="${IMAGE_REPO}:${TAG}"
export IMAGE GCP_PROJECT="$PROJECT" GCP_REGION="$REGION"

cd "$ROOT"

echo "=== docker build $IMAGE (linux/amd64 for Cloud Run) ==="
docker build --platform=linux/amd64 -t "$IMAGE" -t "${IMAGE_REPO}:latest" .

echo "=== push ==="
gcloud auth configure-docker "${REGION}-docker.pkg.dev" --quiet
docker push "$IMAGE"
docker push "${IMAGE_REPO}:latest"

if ! gcloud run services describe "$SERVICE" --project="$PROJECT" --region="$REGION" >/dev/null 2>&1; then
  echo "Cloud Run $SERVICE does not exist. Run the Deploy RAG (prod) workflow after scripts/setup-prod.sh." >&2
  exit 1
fi

echo "=== migrate job ==="
gcloud run services describe "$SERVICE" --project="$PROJECT" --region="$REGION" --format=json > /tmp/rag-service.json
python3 - <<'PY'
import json, os, subprocess
service = json.load(open("/tmp/rag-service.json"))
template = service["spec"]["template"]
spec = template["spec"]
container = spec["containers"][0]
annotations = template.get("metadata", {}).get("annotations", {})
cmd = [
    "gcloud", "run", "jobs", "deploy", "xtt-rag-migrate",
    f"--project={os.environ.get('GCP_PROJECT', 'xttribute')}",
    f"--region={os.environ.get('GCP_REGION', 'us-central1')}",
    f"--image={os.environ['IMAGE']}",
    "--command=/bin/sh",
    "--args=scripts/migrate.sh",
    "--max-retries=0",
    "--task-timeout=10m",
    "--quiet",
]
sa = spec.get("serviceAccountName")
if sa:
    cmd.append(f"--service-account={sa}")
if annotations.get("run.googleapis.com/cloudsql-instances"):
    cmd.append("--set-cloudsql-instances=" + annotations["run.googleapis.com/cloudsql-instances"])
if annotations.get("run.googleapis.com/vpc-access-connector"):
    cmd.append("--vpc-connector=" + annotations["run.googleapis.com/vpc-access-connector"])
if annotations.get("run.googleapis.com/network-interfaces"):
    iface = json.loads(annotations["run.googleapis.com/network-interfaces"])[0]
    if iface.get("network"):
        cmd.append("--network=" + iface["network"])
    if iface.get("subnetwork"):
        cmd.append("--subnet=" + iface["subnetwork"])
elif annotations.get("run.googleapis.com/network"):
    cmd.append("--network=" + annotations["run.googleapis.com/network"])
if annotations.get("run.googleapis.com/vpc-access-egress"):
    cmd.append("--vpc-egress=" + annotations["run.googleapis.com/vpc-access-egress"])
db = next((item for item in container.get("env") or [] if item.get("name") == "DATABASE_URL"), None)
if not db:
    raise SystemExit("xtt-rag has no DATABASE_URL")
if "value" in db:
    cmd.append("--set-env-vars=^|^DATABASE_URL=" + db["value"])
else:
    ref = db["valueFrom"]["secretKeyRef"]
    cmd.append(f"--set-secrets=DATABASE_URL={ref['name']}:{ref.get('key', 'latest')}")
subprocess.check_call(cmd)
PY
gcloud run jobs execute xtt-rag-migrate --project="$PROJECT" --region="$REGION" --wait

echo "=== Cloud Run deploy (image only) ==="
gcloud run deploy "$SERVICE" \
  --project="$PROJECT" \
  --region="$REGION" \
  --image="$IMAGE" \
  --quiet

echo "=== route /rag ==="
bash "$ROOT/scripts/setup-prod-rag-paths.sh"

echo "DONE — image $IMAGE"
echo "Smoke: GET https://api.xttribute.com/rag/health"
