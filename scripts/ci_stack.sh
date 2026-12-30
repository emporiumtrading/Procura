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
sed -i 's|^site_url = .*|site_url = "https://localhost:8443"|;s|^additional_redirect_urls = .*|additional_redirect_urls = ["https://localhost:8443/**"]|' supabase/config.toml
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
# Create a temporary issuer only for this disposable browser profile. No system trust changes.
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj "/CN=Procura isolated CI" \
  -addext 'basicConstraints=critical,CA:TRUE' -addext 'keyUsage=critical,keyCertSign,cRLSign' \
  -keyout "$work/issuer.key" -out "$work/issuer.crt" 2>/dev/null
openssl req -newkey rsa:2048 -nodes -subj "/CN=localhost" \
  -keyout "$work/key.pem" -out "$work/web.csr" 2>/dev/null
cat > "$work/web.ext" <<EOF
basicConstraints=critical,CA:FALSE
subjectAltName=DNS:localhost
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
EOF
openssl x509 -req -days 1 -in "$work/web.csr" -CA "$work/issuer.crt" -CAkey "$work/issuer.key" \
  -CAcreateserial -extfile "$work/web.ext" -out "$work/cert.pem"
rm "$work/issuer.key"
openssl verify -verify_hostname localhost -CAfile "$work/issuer.crt" "$work/cert.pem"
export PROCURA_BROWSER_HOME="$work/browser"
for dbdir in .pki/nssdb .local/share/pki/nssdb; do
  db="$PROCURA_BROWSER_HOME/$dbdir"
  mkdir -p "$db"
  certutil -N --empty-password -d "sql:$db"
  certutil -A -d "sql:$db" -n procura-ci -t "C,," -i "$work/issuer.crt"
done

# Build the candidate and previous API from their own allowlisted Docker contexts.
test "$(git -C previous-api rev-parse HEAD)" = 936a296feeed3317de1c628a9d2fdbc28911b0d3
mkdir "$work/evidence"
export PROCURA_REVISION="$(git rev-parse HEAD)"
for component in backend previous-api; do
  context=backend
  if [[ "$component" = previous-api ]]; then context=previous-api/backend; fi
  docker build --build-arg PROCURA_REVISION --metadata-file "$work/$component.json" -t "procura-ci-$component" "$context"
  docker run --rm --network none --entrypoint python "procura-ci-$component" -m pip check
  docker run --rm --network none --entrypoint python "procura-ci-$component" \
    -m pip list --disable-pip-version-check --format=freeze > "$work/evidence/$component-packages.txt"
done
python scripts/ci_wheels.py --inventory "$work/evidence/backend-packages.txt"
# Only the generated public anon key enters the frontend build.
export VITE_SUPABASE_ANON_KEY="$(python -c 'import json,sys;print(json.load(open(sys.argv[1]))["ANON_KEY"])' "$work/stack.json")"
docker build -q --build-arg PROCURA_REVISION --metadata-file "$work/frontend.json" --build-arg VITE_API_URL=/api --build-arg VITE_SUPABASE_URL=https://localhost:8443 \
  --build-arg VITE_SUPABASE_ANON_KEY -t procura-ci-frontend .
unset VITE_SUPABASE_ANON_KEY
{
  echo "checkout=$(git rev-parse HEAD)"
  echo "tree=$(git rev-parse HEAD^{tree})"
  sha256sum backend/runtime-linux-py311.lock
  echo "previous=$(git -C previous-api rev-parse HEAD)"
  echo "run=$GITHUB_RUN_ID attempt=$GITHUB_RUN_ATTEMPT"
  for component in backend previous-api frontend; do
    id="$(docker image inspect --format '{{.Id}}' "procura-ci-$component")"
    digest="$(jq -er '."containerimage.digest"' "$work/$component.json")"
    docker save -o "$work/image.tar" "procura-ci-$component"
    config="$(python scripts/ci_image.py "$work/image.tar" "$work/$component.json")"
    rm "$work/image.tar"
    echo "$component local_id=$id build_digest=$digest config=$config"
    [[ "$id" =~ ^sha256:[0-9a-f]{64}$ && "$digest" =~ ^sha256:[0-9a-f]{64}$ && "$config" =~ ^sha256:[0-9a-f]{64}$ ]]
    [[ "$id" = "$digest" || "$id" = "$config" ]]
    printf '%s\n' "$id" > "$work/$component.id"
  done
  (cd "$work/evidence" && sha256sum *-packages.txt)
} | tee "$work/evidence/images.txt"
frontend="$(cat "$work/frontend.id")"
docker run --rm --network none --entrypoint cat "$frontend" /etc/nginx/conf.d/default.conf > "$work/shipped.conf"
cmp nginx.conf "$work/shipped.conf"
# Only the test listener, internal network addresses, access logging and local Auth route vary.
sed -e 's|http://router:8080|http://127.0.0.1:18080|' \
    -e 's|listen 80;|listen 127.0.0.1:8443 ssl; access_log off; ssl_certificate /etc/nginx/test.crt; ssl_certificate_key /etc/nginx/test.key; location /auth/v1/ { proxy_pass http://127.0.0.1:54321; }|' \
    "$work/shipped.conf" > "$work/default.conf"
# Exercise the checked-in Compose router, exposing only a runner-local port.
sed -e 's/bind :8080/bind 127.0.0.1:18080/' -e 's/backend:8001/127.0.0.1:8001/' haproxy.cfg > "$work/haproxy.cfg"
chmod 644 "$work/haproxy.cfg"
router_image="$(awk '/image: haproxy:/ {print $2}' docker-compose.yml)"
docker run --detach --name procura-ci-router --network host \
  -v "$work/haproxy.cfg:/usr/local/etc/haproxy/haproxy.cfg:ro" "$router_image"
trap 'docker rm -f procura-ci-router procura-ci-web procura-ci-api >/dev/null 2>&1 || true' EXIT
docker run --detach --name procura-ci-web --network host --no-healthcheck \
  -v "$work/default.conf:/etc/nginx/conf.d/default.conf:ro" \
  -v "$work/cert.pem:/etc/nginx/test.crt:ro" -v "$work/key.pem:/etc/nginx/test.key:ro" \
  --entrypoint nginx "$frontend" -g 'daemon off;'
sleep 1
if [ "$(docker inspect -f '{{.State.Running}}' procura-ci-router)" != true ]; then
  docker logs procura-ci-router
  exit 1
fi
curl --silent --show-error --fail --noproxy '*' --cacert "$work/issuer.crt" https://localhost:8443/ >/dev/null
python -m scripts.ci_stack
