#!/usr/bin/env bash
# Runs one image, saves some sample data, swaps in another image on the same folders, and checks it's all still there.
set -euo pipefail
old=$1 new=$2 work=$(mktemp -d) key=$(printf %s sample:sample-key | base64)
mkdir "$work/config" "$work/data"
# A list typed in the file, as version 1.0 needed, and a Tesla app's key, which version 1 locks and version 2 deletes
echo '{"want": {"home": "Springfield, IL", "models": ["Model S"], "price": 15500}, "accounts": [{"owner": "user:sam", "name": "Main", "client_id": "sample-id", "client_secret": "sample-secret"}]}' > "$work/config/config.json"
run() { docker rm -f finder >/dev/null 2>&1 || true; docker run -d --name finder --network host -v "$work/config:/config" -v "$work/data:/data" "$1" >/dev/null
        for _ in $(seq 30); do curl -fs http://127.0.0.1:8080/healthz && return; sleep 1; done; docker logs finder; exit 1; }
mcp=8080  # version 1 had the connector on a port of its own
rpc() { curl -fsS "http://127.0.0.1:$mcp/mcp" -H "Authorization: Basic $key" -H "Content-Type: application/json" \
        -d "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"tools/call\",\"params\":{\"name\":\"$1\",\"arguments\":$2}}"; }
web() { curl -fsS -H "Remote-User: sam" -H "Remote-Name: Sam" "$@"; }

config() { docker exec finder python3 -c '
import json; c = json.load(open("/config/config.json")); [c.pop(k, None) for k in ("accounts", "tesla_keys", "stop_at_cents", "connector_port")]; print(json.dumps(c, sort_keys=True))'; }

run "$old"
curl -fs http://127.0.0.1:8081/healthz && mcp=8081
csrf=$(web http://127.0.0.1:8080/preferences | grep -o 'name="csrf" value="[^"]*"' | head -1 | cut -d'"' -f4)
web -o /dev/null http://127.0.0.1:8080/connector --data-urlencode "csrf=$csrf" -d do=on
vin=$(cd "$(dirname "$0")" && python3 -c 'import fakes; print(fakes.GOOD)')
rpc save_found_cars "{\"cars\":[{\"vin\":\"$vin\",\"price\":19000,\"trim\":\"100D\",\"location\":\"Chicago, IL\"}]}" | grep -q added
before=$(config)

run "$new"
mcp=8080
rpc list_found_cars '{}' | grep -q "$vin"     # the connector's key still works
web http://127.0.0.1:8080/ | grep -q '\$19,000'
[ "$before" = "$(config)" ] || { echo "The config file lost something during the update"; exit 1; }
! docker exec finder grep -q "accounts\|locked:\|sample-secret" /config/config.json || { echo "The old Tesla key is still in the config file"; exit 1; }
[ "$(docker exec finder sh -c 'grep Uid /proc/1/status | cut -f2')" = 10001 ] || { echo "Still root"; exit 1; }
[ "$(docker inspect -f '{{.State.Restarting}}' finder)" = false ]
# the list from the file carries over, and one saved on the page survives a restart
prefs() { web http://127.0.0.1:8080/preferences; }
prefs | grep -q 'value="Springfield, IL"'
prefs | grep -q 'value="15500"'
web -o /dev/null http://127.0.0.1:8080/preferences --data-urlencode "csrf=$csrf" --data-urlencode "home=Boulder, CO" -d price=17500
run "$new"
prefs | grep -q 'value="Boulder, CO"'
rpc list_found_cars '{}' | grep -q "$vin"
docker rm -f finder >/dev/null
echo "Updated from $old to $new with everything kept."
