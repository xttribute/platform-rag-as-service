#!/usr/bin/env bash
# Send /rag and /rag/* on api.xttribute.com to Cloud Run xtt-rag.
# Insert before the OMS /* catch-all.
set -euo pipefail

PROJECT="${GCP_PROJECT:-xttribute}"
REGION="${GCP_REGION:-us-central1}"
URL_MAP="${URL_MAP:-xtt-url-map}"
API_HOST="${API_HOST:-api.xttribute.com}"
SERVICE="${CLOUD_RUN_SERVICE:-xtt-rag}"
BACKEND="${BACKEND_NAME:-xtt-bes-rag}"

echo "=== serverless NEG + backend for ${SERVICE} ==="
if ! gcloud compute network-endpoint-groups describe xtt-neg-rag --region="$REGION" --project="$PROJECT" >/dev/null 2>&1; then
  gcloud compute network-endpoint-groups create xtt-neg-rag \
    --project="$PROJECT" \
    --region="$REGION" \
    --network-endpoint-type=serverless \
    --cloud-run-service="$SERVICE"
fi
if ! gcloud compute backend-services describe "$BACKEND" --global --project="$PROJECT" >/dev/null 2>&1; then
  gcloud compute backend-services create "$BACKEND" \
    --project="$PROJECT" \
    --global \
    --load-balancing-scheme=EXTERNAL_MANAGED
  gcloud compute backend-services add-backend "$BACKEND" \
    --project="$PROJECT" \
    --global \
    --network-endpoint-group=xtt-neg-rag \
    --network-endpoint-group-region="$REGION"
fi

echo "=== current ${API_HOST} path rules ==="
gcloud compute url-maps export "$URL_MAP" --project="$PROJECT" --destination=/tmp/xtt-url-map.yaml --quiet

python3 - <<'PY'
import pathlib, sys
try:
    import yaml
except ImportError:
    import subprocess
    subprocess.check_call([sys.executable, "-m", "pip", "install", "pyyaml", "-q"])
    import yaml

path = pathlib.Path("/tmp/xtt-url-map.yaml")
data = yaml.safe_load(path.read_text())
api_host = "api.xttribute.com"
rag_paths = ["/rag", "/rag/*"]
backend = "https://www.googleapis.com/compute/v1/projects/xttribute/global/backendServices/xtt-bes-rag"

matcher_name = None
for rule in data.get("hostRules") or []:
    if api_host in (rule.get("hosts") or []):
        matcher_name = rule.get("pathMatcher")
        break
if not matcher_name:
    raise SystemExit(f"No host rule for {api_host}")

matcher = next((item for item in data.get("pathMatchers") or [] if item.get("name") == matcher_name), None)
if matcher is None:
    raise SystemExit(f"Missing path matcher {matcher_name}")

route_rules = matcher.get("routeRules") or []
if route_rules:
    existing = set()
    priorities = []
    for rule in route_rules:
        if rule.get("priority") is not None:
            priorities.append(int(rule["priority"]))
        for item in rule.get("matchRules") or []:
            if item.get("prefixMatch"):
                existing.add(item["prefixMatch"])
    if "/rag" not in existing:
        next_priority = (min(priorities) - 1) if priorities else 1
        if next_priority < 0:
            next_priority = 0
        route_rules.insert(0, {
            "priority": next_priority,
            "matchRules": [{"prefixMatch": "/rag"}],
            "service": backend,
        })
        matcher["routeRules"] = route_rules
        print("Adding RAG routeRule /rag")
    else:
        print("RAG routeRule already present")
else:
    path_rules = matcher.setdefault("pathRules", [])
    existing = set()
    for rule in path_rules:
        existing.update(rule.get("paths") or [])
    missing = [p for p in rag_paths if p not in existing]
    path_rules[:] = [rule for rule in path_rules if not set(rule.get("paths") or []).intersection(rag_paths)]
    path_rules.insert(0, {"paths": rag_paths, "service": backend})
    matcher["pathRules"] = path_rules
    print("Moved RAG pathRules to the front:", ", ".join(rag_paths), "missing_before=", missing)

path.write_text(yaml.safe_dump(data, sort_keys=False))
PY

gcloud compute url-maps import "$URL_MAP" --project="$PROJECT" --source=/tmp/xtt-url-map.yaml --quiet
echo "RAG API paths now target ${SERVICE}"
