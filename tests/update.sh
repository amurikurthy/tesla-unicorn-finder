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
import json; c = json.load(open("/config/config.json")); [c.pop(k, None) for k in ("accounts", "tesla_keys", "stop_at_cents", "connector_port", "want_list")]; print(json.dumps(c, sort_keys=True))'; }

run "$old"
curl -fs http://127.0.0.1:8081/healthz && mcp=8081
csrf=$(web http://127.0.0.1:8080/connector | grep -o 'name="csrf" value="[^"]*"' | head -1 | cut -d'"' -f4)
web -o /dev/null http://127.0.0.1:8080/connector --data-urlencode "csrf=$csrf" -d do=on
read -r vin gone < <(cd "$(dirname "$0")" && python3 -c 'import fakes; print(fakes.GOOD, fakes.PLAIN)')
rpc save_found_cars "{\"cars\":[{\"vin\":\"$vin\",\"price\":19000,\"trim\":\"100D\",\"location\":\"Chicago, IL\"}]}" | grep -q added
rpc save_found_cars "{\"cars\":[{\"vin\":\"$gone\",\"price\":9000,\"dismissed\":true}]}" | grep -q added
# what the person is looking for: on the Preferences page up to version 2.0, through the connector since
web -o /dev/null http://127.0.0.1:8080/preferences --data-urlencode "csrf=$csrf" --data-urlencode "home=Boulder, CO" -d models="Model S" -d price=17500 2>/dev/null && dismissed=1 || rpc set_want_list '{"home":"Boulder, CO","models":["Model S"],"price":17500}' | grep -q saved
before=$(config)

run "$new"
mcp=8080
rpc list_found_cars '{}' | grep -q "$vin"     # the connector's key still works
web http://127.0.0.1:8080/ | grep -q '\$19,000'
[ "$before" = "$(config)" ] || { echo "The config file lost something during the update"; exit 1; }
! docker exec finder grep -q "accounts\|locked:\|sample-secret" /config/config.json || { echo "The old Tesla key is still in the config file"; exit 1; }
[ "$(docker exec finder sh -c 'grep Uid /proc/1/status | cut -f2')" = 10001 ] || { echo "Still root"; exit 1; }
[ "$(docker inspect -f '{{.State.Restarting}}' finder)" = false ]
# the list carries over, a dismissed car stays out of the way, and what's entered on the page survives a restart
wants() { rpc list_found_cars '{}' | python3 -c 'import json, sys; w = json.loads(json.load(sys.stdin)["result"]["content"][0]["text"])["want_list"]; assert (w["home"], w["price"], w["models"]) == ("Boulder, CO", 17500, ["Model S"]), w'; }
wants
# only version 2.0 and older let Claude dismiss a car
[ -z "${dismissed:-}" ] || rpc check_cars "{\"cars\":[{\"vin\":\"$gone\"}]}" | grep -q '\\"answer\\": \\"no\\"' || { echo "A dismissed car came back"; exit 1; }
id=$(rpc list_found_cars "{\"vin\":\"$vin\"}" | grep -o '\\"id\\": [0-9]*' | head -1 | grep -o '[0-9]*')
web -o /dev/null http://127.0.0.1:8080/edit --data-urlencode "csrf=$csrf" -d car="$id" -d price=16500
web http://127.0.0.1:8080/answer --data-urlencode "csrf=$csrf" -d car="$id" -d answer=yes -d reasons=price -d words=Sample | grep -q "Interested: price. Sample"
web http://127.0.0.1:8080/note --data-urlencode "csrf=$csrf" -d car="$id" -d memo=Remember | grep -q Remember
run "$new"
wants
back=$(rpc list_found_cars "{\"vin\":\"$vin\"}")
for x in '\"now\": 16500' '\"ad_said\": 19000' '\"note\": \"Sample\"' '\"answer\": \"yes\"' '\"own_note\": \"Remember\"'; do grep -qF "$x" <<< "$back" || { echo "Lost in a restart: $x"; exit 1; }; done
docker rm -f finder >/dev/null
echo "Updated from $old to $new with everything kept."
