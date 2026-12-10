#!/usr/bin/env bash
# Build the Hugging Face Space bundle (backend + demo corpus) and upload it.
# Usage: scripts/deploy_space.sh <hf-user>/<space-name>
# Secrets (GROQ_API_KEY, BALLAST_ADMIN_TOKEN) are set by you in the Space settings, never uploaded here.
set -euo pipefail
SPACE="${1:?usage: scripts/deploy_space.sh <hf-user>/<space-name>}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

mkdir -p "$STAGE/backend"
cp "$ROOT/deploy/huggingface/Dockerfile" "$STAGE/Dockerfile"
cp "$ROOT/deploy/huggingface/README.md" "$STAGE/README.md"
cp "$ROOT/backend/pyproject.toml" "$ROOT/backend/uv.lock" "$ROOT/backend/.python-version" "$STAGE/backend/"
rsync -a --exclude '__pycache__' "$ROOT/backend/app" "$ROOT/backend/config" "$STAGE/backend/"
rsync -a "$ROOT/data" "$STAGE/"

# refuse to upload anything that looks like a credential
if grep -rqE "gsk_[A-Za-z0-9]{20,}|hf_[A-Za-z0-9]{20,}" "$STAGE"; then
  echo "refusing to upload: a credential-like string was found in the bundle" >&2
  exit 1
fi

hf repo create "$SPACE" --repo-type space --space_sdk docker --exist-ok >/dev/null 2>&1 || true
hf upload "$SPACE" "$STAGE" . --repo-type space --commit-message "Deploy Ballast API"
echo "Space: https://huggingface.co/spaces/$SPACE"
