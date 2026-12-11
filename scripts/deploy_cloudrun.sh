#!/usr/bin/env bash
# Deploy the Ballast API to Google Cloud Run (built remotely by Cloud Build for linux/amd64).
#
#   scripts/deploy_cloudrun.sh <gcp-project> [region] [cors-origin]
#
# Free-tier friendly: scales to zero, 1 GiB, one instance (traces and the cache live in that instance).
# Secrets are referenced from Secret Manager and created by you, never passed through this script:
#   groq-api-key         -> GROQ_API_KEY
#   ballast-admin-token  -> BALLAST_ADMIN_TOKEN
# If they don't exist yet the service still deploys and runs on the simulated provider.
set -euo pipefail
PROJECT="${1:?usage: scripts/deploy_cloudrun.sh <gcp-project> [region] [cors-origin]}"
REGION="${2:-us-central1}"
CORS_ORIGIN="${3:-}"
SERVICE="ballast-api"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

mkdir -p "$STAGE/backend"
cp "$ROOT/deploy/huggingface/Dockerfile" "$STAGE/Dockerfile"
cp "$ROOT/backend/pyproject.toml" "$ROOT/backend/uv.lock" "$ROOT/backend/.python-version" "$STAGE/backend/"
rsync -a --exclude '__pycache__' "$ROOT/backend/app" "$ROOT/backend/config" "$STAGE/backend/"
rsync -a "$ROOT/data" "$STAGE/"
if grep -rqE "gsk_[A-Za-z0-9]{20,}|hf_[A-Za-z0-9]{20,}" "$STAGE"; then
  echo "refusing to deploy: a credential-like string was found in the bundle" >&2
  exit 1
fi

# Non-secret configuration. JSON values need a YAML file (gcloud's --set-env-vars splits on commas).
ORIGINS='["http://localhost:3000"'
[ -n "$CORS_ORIGIN" ] && ORIGINS="$ORIGINS, \"$CORS_ORIGIN\""
ORIGINS="$ORIGINS]"
BUILD="$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo unknown)"
cat > "$STAGE/.env.yaml" <<EOF
BALLAST_LLM_MODE: auto
BALLAST_CORS_ORIGINS: '$ORIGINS'
BALLAST_BUILD: '$BUILD'
BALLAST_ONNX_THREADS: '1'  # matches --cpu 1 below; more threads only fight over one CPU
EOF

SECRETS=()
for pair in "GROQ_API_KEY=groq-api-key" "BALLAST_ADMIN_TOKEN=ballast-admin-token"; do
  name="${pair#*=}"
  if gcloud secrets describe "$name" --project "$PROJECT" >/dev/null 2>&1; then
    SECRETS+=("${pair}:latest")
  else
    echo "note: secret '$name' not found; deploying without it" >&2
  fi
done
SECRET_FLAG=()
if [ ${#SECRETS[@]} -gt 0 ]; then
  SECRET_FLAG=(--set-secrets "$(IFS=,; echo "${SECRETS[*]}")")
fi

gcloud run deploy "$SERVICE" \
  --project "$PROJECT" --region "$REGION" --source "$STAGE" \
  --port 7860 --memory 1Gi --cpu 1 --min-instances 0 --max-instances 1 --concurrency 40 --timeout 300 \
  --cpu-boost --allow-unauthenticated --env-vars-file "$STAGE/.env.yaml" ${SECRET_FLAG[@]+"${SECRET_FLAG[@]}"} --quiet
gcloud run services describe "$SERVICE" --project "$PROJECT" --region "$REGION" --format 'value(status.url)'
