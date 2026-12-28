#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

docker compose -f infra/compose.yaml config --quiet
docker compose -f infra/compose.yaml -f infra/compose.qemu.yaml config --quiet
ghcr=(docker compose --env-file /dev/null -f infra/compose.ghcr.yaml config)
unset FINANCE_IMAGE_TAG
if "${ghcr[@]}" --quiet 2>/dev/null || FINANCE_IMAGE_TAG='' "${ghcr[@]}" --quiet 2>/dev/null; then
  echo "O Compose aceitou uma versão ausente ou vazia." >&2
  exit 1
fi

export FINANCE_IMAGE_TAG="sha-${GITHUB_SHA:-local}"
"${ghcr[@]}" --quiet
images=$("${ghcr[@]}" --images | sort)
expected=$(printf 'ghcr.io/douglasdalves/homelab-finance-%s:%s\n' \
  api "$FINANCE_IMAGE_TAG" web "$FINANCE_IMAGE_TAG")
if [[ "$images" != "$expected" ]]; then
  echo "As referências de imagem não correspondem ao par esperado." >&2
  exit 1
fi
echo "PASS: Compose local, tag obrigatória e imagens GHCR"
