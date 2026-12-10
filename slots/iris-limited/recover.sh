#!/usr/bin/env bash
set -Eeuo pipefail
stage="$1"
exec 9>/run/lock/mcpsubstrates-color.lock
flock -w 150 9
live="$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/etc/caddy/Caddyfile"}}{{.Source}}{{end}}{{end}}' caddy)"
test -s "$stage/before.Caddyfile"
if cmp -s "$live" "$stage/opt-in.Caddyfile"; then
    cat "$stage/before.Caddyfile" > "$live"
else
    cmp -s "$live" "$stage/before.Caddyfile"
fi
docker stop --time 2 mcpsubstrates-iris-limited-opt-in >/dev/null
dashboard=https://mcpsubstrates.uncletallest-productions.org/dashboard
curl_command=(curl --silent --show-error --max-time 24 --resolve mcpsubstrates.uncletallest-productions.org:443:127.0.0.1)
if ! "${curl_command[@]}" --fail -D - -o /dev/null "$dashboard" |
     tr -d '\r' | awk 'tolower($0)=="x-iris-drive-picker: pilot" {seen=1} END {exit !seen}'; then
    docker exec -i caddy caddy reload --config - --adapter caddyfile < "$stage/before.Caddyfile"
fi
"${curl_command[@]}" --fail -D - -o /dev/null "$dashboard" |
    tr -d '\r' | awk 'tolower($0)=="x-iris-drive-picker: pilot" {seen=1} END {exit !seen}'
"${curl_command[@]}" --fail https://mcpsubstrates.uncletallest-productions.org/health >/dev/null
echo 'Previous dashboard and hub health confirmed; opt-in candidate is stopped.'
