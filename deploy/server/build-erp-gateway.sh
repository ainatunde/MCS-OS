#!/usr/bin/env bash
# ==============================================================================
# Build the pinned MCS-ERP gateway image on the VPS.
#
# Coolify builds MCS-OS from this repository, but the ERP gateway comes from MCS-ERP, so its image is
# built here, on the same Docker host, and named by the exact MCS-ERP commit it was built from.
#
#   build-erp-gateway.sh [COMMIT]
#
# COMMIT (a full 40-character SHA) defaults to the head of $GIT_BRANCH (main). Reads the MCS-ERP repository over SSH with the
# deploy key that provision-mcs.sh installs. Idempotent: an image that already exists is reused.
# Prints two lines for the caller and Coolify:
#   MCS_ERP_GATEWAY_IMAGE=mcs-erp-gateway:<12-char commit>
#   MCS_ERP_SOURCE_COMMIT=<full commit>
# ==============================================================================
set -euo pipefail

REPO=${GITHUB_REPO_ERP:-ainatunde/MCS-ERP}
BRANCH=${GIT_BRANCH:-main}
KEYFILE=${MCS_GITHUB_DEPLOY_KEY:-/root/.ssh/mcs_github_deploy}
WANT=${1:-${MCS_ERP_GATEWAY_COMMIT:-}}

[[ -f $KEYFILE ]] || { echo "missing deploy key $KEYFILE (run provision-mcs.sh first)" >&2; exit 1; }
export GIT_SSH_COMMAND="ssh -i $KEYFILE -o StrictHostKeyChecking=accept-new -o BatchMode=yes"
URL="git@github.com:$REPO.git"

if [[ -z $WANT ]]; then
  WANT=$(git ls-remote "$URL" "refs/heads/$BRANCH" | cut -f1)
  [[ -n $WANT ]] || { echo "could not resolve $REPO $BRANCH" >&2; exit 1; }
fi
[[ $WANT =~ ^[0-9a-f]{40}$ ]] || { echo "commit must be a full 40-character SHA, got '$WANT'" >&2; exit 1; }

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
git -C "$WORK" init -q
git -C "$WORK" remote add origin "$URL"
git -C "$WORK" fetch -q --depth 1 origin "$WANT"
git -C "$WORK" checkout -q FETCH_HEAD
COMMIT=$(git -C "$WORK" rev-parse HEAD)
IMAGE="mcs-erp-gateway:${COMMIT:0:12}"

if docker image inspect "$IMAGE" >/dev/null 2>&1; then
  echo "Image $IMAGE already present." >&2
else
  echo "Building $IMAGE from $REPO@$COMMIT ..." >&2
  docker build -q -f "$WORK/integrations/Dockerfile" -t "$IMAGE" \
    --label "org.opencontainers.image.source=https://github.com/$REPO" \
    --label "org.opencontainers.image.revision=$COMMIT" "$WORK" >/dev/null
fi

echo "MCS_ERP_GATEWAY_IMAGE=$IMAGE"
echo "MCS_ERP_SOURCE_COMMIT=$COMMIT"
