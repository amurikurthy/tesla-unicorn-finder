#!/usr/bin/env bash
# Starts the app from the README's compose file and checks that a container on the same network reaches both ports by name.
set -euo pipefail
work=$(mktemp -d); mkdir "$work/docker"
sed -n '/^```yaml$/,/^```$/p' "$(dirname "$0")/../README.md" | sed '/^```/d' > "$work/docker/docker-compose.yml"
cd "$work/docker"
app=tesla-unicorn-finder
docker compose up -d --pull never "$app"
from() { docker run --rm --network "$app" curlimages/curl -s "$@"; }
for _ in $(seq 30); do from -f "http://$app:8080/healthz" && ok=1 && break; sleep 1; done
[ "${ok:-}" = 1 ] || { docker logs "$app"; exit 1; }
code() { from -o /dev/null -w '%{http_code}' "$@"; }
[ "$(code "http://$app:8080/")" = 401 ] || { echo "The page opened without a login"; exit 1; }
[ "$(code -H 'Remote-User: sam' "http://$app:8080/")" = 200 ] || { echo "The page didn't open with a login"; exit 1; }
from -H 'Remote-User: sam' "http://$app:8080/" | grep -q "Set your preferences" || { echo "A first visit doesn't point to Preferences"; exit 1; }
[ "$(code -X POST -H 'Content-Type: application/json' -d '{}' "http://$app:8081/mcp")" = 401 ] || { echo "The connector answered without a key"; exit 1; }
[ "$(code "http://$app:8080/.well-known/appspecific/com.tesla.3p.public-key.pem")" = 404 ] || { echo "The path for Tesla's key isn't open, or shows something before there's a key"; exit 1; }
[ -z "$(docker port "$app")" ] || { echo "A port is published"; exit 1; }
docker compose down
echo "A second container reached both ports by name, and nothing is published."
