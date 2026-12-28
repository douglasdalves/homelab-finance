#!/usr/bin/env bash
set -euo pipefail

# The production Compose uses fixed container names. Run only on a fresh hosted VM.
[[ "${FINANCE_RUNNER:-}" == github-hosted && "${GITHUB_ACTIONS:-}" == true ]]
[[ "${FINANCE_IMAGE_TAG:?}" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]
export FINANCE_DATA_HOST_DIR
FINANCE_DATA_HOST_DIR=$(mktemp -d "$RUNNER_TEMP/finance-release.XXXXXXXX")
sudo chown 10001:10001 "$FINANCE_DATA_HOST_DIR"
stack=(docker compose -p finance-release-test -f infra/compose.ghcr.yaml)
trap '"${stack[@]}" down' EXIT
"${stack[@]}" up -d --pull always --wait --wait-timeout 120
curl -fsS --max-time 10 http://127.0.0.1:8085/api/health | jq -e '.ok == true'
curl -fsS --max-time 10 http://127.0.0.1:8085/dashboard.html | cmp - web/dashboard.html
