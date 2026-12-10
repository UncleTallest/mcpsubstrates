#!/usr/bin/env bash
set -Eeuo pipefail

repo="$(cd "$(dirname "$0")/.." && pwd)"
blue_upstream="${MCP_BLUE_APP_UPSTREAM:-mcpsubstrates}"
case "$blue_upstream" in
    mcpsubstrates|mcpsubstrates-blue-policy) ;;
    *) echo "Unknown blue application upstream." >&2; exit 2 ;;
esac
case "${1:-}" in
    arm-blue|blue) upstream="$blue_upstream" ;;
    green)
        if [[ $# != 4 ]]; then
            echo "Usage: sudo bash deployment/switch-color.sh green GOOGLE_ACCOUNT FOLDER_ID EXPECTED_CHILD_ID < hub-token" >&2
            exit 2
        fi
        upstream=mcpsubstrates-green
        ;;
    *) echo "Expected arm-blue, green, or blue." >&2; exit 2 ;;
esac

exec 9>/run/lock/mcpsubstrates-color.lock
flock -n 9
umask 077
state="$(mktemp -d /var/tmp/mcpsubstrates-color.XXXXXXXX)"
template="$repo/deployment/Caddyfile.slots"
sed -e "s/__APP_UPSTREAM__/$blue_upstream/" -e 's/__APP_COLOR__/blue/' "$template" > "$state/blue"
sed -e 's/__APP_UPSTREAM__/mcpsubstrates-green/' -e 's/__APP_COLOR__/green/' "$template" > "$state/green"
live="$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/etc/caddy/Caddyfile"}}{{.Source}}{{end}}{{end}}' caddy)"
[[ -n "$live" && -f "$live" ]] || { echo "Cannot identify the mounted Caddyfile." >&2; exit 1; }
cp -p "$live" "$state/original"
if [[ "$1" == arm-blue ]]; then
    cmp -s "$state/original" "$repo/Caddyfile" || {
        echo "The active Caddyfile differs from the checked-in bootstrap file." >&2
        exit 1
    }
elif ! cmp -s "$state/original" "$state/blue" && ! cmp -s "$state/original" "$state/green"; then
    echo "Arm the original blue route before switching a live color." >&2
    exit 1
fi

mount_source() {
    docker inspect --format '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Source}}{{end}}{{end}}' "$1"
}
authoritative_data="$(mount_source mcpsubstrates)"
[[ -n "$authoritative_data" && "$(mount_source "$blue_upstream")" == "$authoritative_data" &&
   "$(mount_source "$upstream")" == "$authoritative_data" ]] || {
    echo "Both application routes must use the authoritative database." >&2
    exit 1
}
if [[ "$1" == green ]]; then
    docker exec -i mcpsubstrates-green python3 -B -c "$(cat "$repo/deployment/smoke-green.py")" \
        --account "$2" --folder-id "$3" --expected-child-id "$4"
fi
docker exec caddy wget -q -T 10 -O /dev/null "http://$upstream:8000/health"

color=blue
desired="$state/blue"
if [[ "$upstream" == mcpsubstrates-green ]]; then
    color=green
    desired="$state/green"
fi
docker exec -i caddy caddy validate --config - --adapter caddyfile < "$desired"
cmp -s "$live" "$state/original" || { echo "Caddyfile changed during validation." >&2; exit 1; }

# The Docker bind mount follows the existing inode. Keep that inode and back
# up its bytes so restarts use the same configuration as the reload.
restore() {
    trap - ERR
    cat "$state/original" > "$live"
    docker exec -i caddy caddy reload --config - --adapter caddyfile < "$state/original"
}
trap 'restore; exit 1' ERR
cat "$desired" > "$live"
docker exec -i caddy caddy reload --config - --adapter caddyfile < "$desired"
curl --fail --silent --show-error --max-time 15 --dump-header "$state/response-headers" \
    --resolve mcpsubstrates.uncletallest-productions.org:443:127.0.0.1 \
    https://mcpsubstrates.uncletallest-productions.org/health >/dev/null
tr -d '\r' < "$state/response-headers" | grep -Fix "X-MCPSubstrates-Color: $color" >/dev/null
trap - ERR
printf 'Active application upstream: %s. Prior Caddyfile: %s/original\n' "$upstream" "$state"
