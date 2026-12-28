#!/usr/bin/env bash
# Runs the E2E collection (Newman) against the compose environment, which must already be up:
#
#   cp .env.example .env
#   docker compose --profile apps up -d --build --wait
#   e2e/run.sh                       # every scenario
#   e2e/run.sh --folder "1. Fluxo principal"
#
# Reads the ports from .env (or ENV_FILE). Extra arguments go to newman.
set -euo pipefail

cd "$(dirname "$0")"
ENV_FILE=${ENV_FILE:-../.env}
if [ -f "$ENV_FILE" ]; then
  set -a
  # shellcheck disable=SC1090
  . "$ENV_FILE"
  set +a
fi

BASE_URL=${BASE_URL:-http://localhost:${GATEWAY_PORT:-8080}}
MAILPIT_URL=${MAILPIT_URL:-http://localhost:${MAILPIT_UI_PORT:-8025}}
NEWMAN_VERSION=6.2.3

# The .NET images are chiseled (no healthcheck in compose): wait for /health/ready on each published port.
wait_ready() {
  local name=$1 url=$2
  for _ in $(seq 1 90); do
    if curl -fsS -o /dev/null "$url"; then
      echo "ready: $name"
      return 0
    fi
    sleep 2
  done
  echo "not ready after 180s: $name ($url)" >&2
  return 1
}
wait_ready identity-service "http://localhost:${IDENTITY_PORT:-8091}/health/ready"
wait_ready video-api "http://localhost:${VIDEO_API_PORT:-8092}/health/ready"
wait_ready notification-service "http://localhost:${NOTIFICATION_PORT:-8093}/health/ready"
wait_ready gateway "$BASE_URL/.well-known/openid-configuration"

size() { wc -c <"$1" | tr -d ' '; }

mkdir -p results
npx --yes "newman@${NEWMAN_VERSION}" run fiapx.postman_collection.json \
  --working-dir . \
  --env-var "baseUrl=${BASE_URL}" \
  --env-var "mailpitUrl=${MAILPIT_URL}" \
  --env-var "sampleSize=$(size fixtures/sample.mp4)" \
  --env-var "invalidSize=$(size fixtures/not-a-video.mp4)" \
  --reporters cli,junit \
  --reporter-junit-export results/e2e-junit.xml \
  "$@"
