#!/usr/bin/env bash
# FreeLLMAPI v0.16.92. Only the disposable gateway and API test share this loopback.
set -euo pipefail
test "${GITHUB_ACTIONS:-}" = true
test "${RUNNER_ENVIRONMENT:-}" = github-hosted
image=ghcr.io/tashfeenahmed/freellmapi@sha256:49908340cb56c46cac5f5995a29eb39ec107afe2a9566ba56753d529649f25ae
docker pull "$image" >/dev/null
test "$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$image")" = 70b6eb3d54370e4d6c7031868654899a8a5000ff
name="procura-gateway-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
export FREELLMAPI_API_KEY="freellmapi-$(openssl rand -hex 32)"
export ENCRYPTION_KEY="$(openssl rand -hex 32)"
isolate=(--read-only --tmpfs /tmp:rw,nosuid,nodev,noexec,size=96m --cap-drop ALL
  --security-opt no-new-privileges --no-healthcheck --pids-limit 128 --memory 768m --log-driver none)
trap 'docker rm -fv "$name" >/dev/null 2>&1 || true' EXIT
docker run -d --name "$name" --network none --user node "${isolate[@]}" \
  -e FREELLMAPI_API_KEY -e ENCRYPTION_KEY -e FREEAPI_DB_PATH=/tmp/gateway.db \
  --entrypoint node "$image" --input-type=module -e "$(cat scripts/ci_gateway.mjs)" >/dev/null
test "$(docker inspect --format '{{.HostConfig.NetworkMode}}' "$name")" = none
echo "Isolated gateway $image"
docker run --rm -i --network "container:$name" "${isolate[@]}" \
  -e FREELLMAPI_API_KEY -e SUPABASE_URL=http://127.0.0.1:54321 -e ENVIRONMENT=staging \
  -e PROCURA_FREELLMAPI_SANDBOX=true -e PROCURA_LLM_PROVIDER=freellmapi \
  -e LLM_MODEL=procura-synthetic-v1 -e PROCURA_APPROVED_MODEL=freellmapi/procura-synthetic-v1 \
  --entrypoint python procura-backend - <scripts/ci_gateway_client.py
