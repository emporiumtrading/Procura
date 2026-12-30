#!/usr/bin/env bash
# This CI-only stack is never linked to a hosted project.
set -euo pipefail
test "${GITHUB_ACTIONS:-}" = true
test "${RUNNER_ENVIRONMENT:-}" = github-hosted
root="$PWD"
work="$RUNNER_TEMP/procura_ci"
mkdir -m 700 "$work"
cd "$work"
supabase init --yes
sed -i 's/^project_id = .*/project_id = "procura_ci"/' supabase/config.toml
sed -i 's|^site_url = .*|site_url = "https://127.0.0.1:8443"|;s|^additional_redirect_urls = .*|additional_redirect_urls = ["https://127.0.0.1:8443/**"]|' supabase/config.toml
supabase start -x studio,edge-runtime,realtime,logflare,vector,postgres-meta,imgproxy,supavisor > /dev/null
umask 077
supabase status -o json > "$work/stack.json"
db() {
  docker exec -i supabase_db_procura_ci psql -X -v ON_ERROR_STOP=1 -q -U postgres -d postgres
}
cd "$root"
for list in supabase/bootstrap.list supabase/release.list; do
  while read -r file || [[ -n "$file" ]]; do
    [[ -n "$file" ]] || continue
    echo "Applying $file"
    db < "supabase/migrations/$file"
  done < "$list"
done
db < supabase/private_storage.sql
echo "notify pgrst, 'reload schema';" | db
mkdir "$work/definitions"
# Match an inert text string using an isolated test signature database.
printf 'Procura.Synthetic:0:*:%s\n' "$(printf 'Procura inert scanner control' | od -An -v -tx1 | tr -d ' \n')" > "$work/definitions/fixture.ndb"
cat > "$work/scanner.conf" <<EOF
TCPSocket 3310
TCPAddr 127.0.0.1
DatabaseDirectory $work/definitions
Foreground true
StreamMaxLength 55M
EOF
/usr/sbin/clamd --config-file="$work/scanner.conf" &
clam=$!
trap 'kill "$clam" 2>/dev/null || true' EXIT
for i in {1..20}; do
  if nc -z 127.0.0.1 3310; then break; fi
  sleep 1
done
nc -z 127.0.0.1 3310
openssl req -x509 -newkey rsa:2048 -nodes -keyout "$work/key.pem" -out "$work/cert.pem" \
  -days 1 -subj /CN=127.0.0.1 2>/dev/null
export VITE_SUPABASE_ANON_KEY="$(python -c 'import json,sys;print(json.load(open(sys.argv[1]))["ANON_KEY"])' "$work/stack.json")"
VITE_SUPABASE_URL=https://127.0.0.1:8443 VITE_API_URL=/api npm run build
# Exercise the checked-in Compose router, exposing only a runner-local port.
sed -e 's/bind :8080/bind 127.0.0.1:18080/' -e 's/backend:8001/127.0.0.1:8001/' haproxy.cfg > "$work/haproxy.cfg"
chmod 644 "$work/haproxy.cfg"
router_image="$(awk '/image: haproxy:/ {print $2}' docker-compose.yml)"
docker run --detach --name procura-ci-router --network host \
  -v "$work/haproxy.cfg:/usr/local/etc/haproxy/haproxy.cfg:ro" "$router_image"
trap 'docker rm -f procura-ci-router >/dev/null; kill "$clam" 2>/dev/null || true' EXIT
sleep 1
if [ "$(docker inspect -f '{{.State.Running}}' procura-ci-router)" != true ]; then
  docker logs procura-ci-router
  exit 1
fi
python -m scripts.ci_stack
