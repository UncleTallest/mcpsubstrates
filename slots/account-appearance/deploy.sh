#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
stage="$1"
picker_stage="$2"
mode="${3:-promote}"
exec 9>/run/lock/mcpsubstrates-color.lock
flock -n 9
name=mcpsubstrates-account-appearance
old=mcpsubstrates-site-auth
host=mcpsubstrates.uncletallest-productions.org
live="$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/etc/caddy/Caddyfile"}}{{.Source}}{{end}}{{end}}' caddy)"
test -f "$live"
base="https://$host"
request=(curl --silent --show-error --max-time 20 --resolve "$host:443:127.0.0.1")
reload() {
    cat "$1" > "$live"
    docker exec -i caddy caddy reload --config - --adapter caddyfile < "$1"
}
dashboard() {
    install -m 644 "$1" "$picker_stage/app/dashboard.next"
    mv -f "$picker_stage/app/dashboard.next" "$picker_stage/app/dashboard.html"
}
if [[ "$mode" == rollback ]]; then
    cmp -s "$live" "$stage/after.Caddyfile"
    if ! cmp -s "$picker_stage/app/dashboard.html" "$stage/dashboard.html" &&
       ! cmp -s "$picker_stage/app/dashboard.html" "$stage/dashboard-identity.html"; then
        cmp -s "$picker_stage/app/dashboard.html" "$stage/dashboard-heading.html"
    fi
    dashboard "$stage/dashboard-before.html"
    reload "$stage/before.Caddyfile"
    "${request[@]}" --fail "$base/dashboard" | cmp - "$stage/dashboard-before.html"
    docker stop "$name" >/dev/null
    exit
fi

[[ "$mode" == promote ]]
test ! -f "$stage/before.Caddyfile"
cmp -s "$picker_stage/app/dashboard.html" "$stage/dashboard-before.html"
"${request[@]}" --fail "$base/dashboard" | cmp - "$stage/dashboard-before.html"
"${request[@]}" --fail "$base/.well-known/oauth-authorization-server" > "$stage/oauth-before.json"
"${request[@]}" --fail "$base/.well-known/oauth-protected-resource/mcp" > "$stage/resource-before.json"
cp -p "$live" "$stage/before.Caddyfile"
python3 - "$stage" "$name" <<'PY'
import sys
from pathlib import Path
stage, name = Path(sys.argv[1]), sys.argv[2]
source = (stage / "before.Caddyfile").read_text()
where = "\t\thandle @legacyAuth {\n"
assert source.count(where) == 1
block = "\t\t@appearanceAuth path /authorize /login /request-access /register /token /revoke /.well-known/oauth-* /assets/shell-theme.css /assets/shell-theme.js\n"
block += "\t\thandle @appearanceAuth {\n"
block += "\t\t\theader X-MCPSubstrates-Auth-Theme site\n"
block += f"\t\t\treverse_proxy {name}:8000\n"
block += "\t\t}\n"
(stage / "after.Caddyfile").write_text(source.replace(where, block + where))
PY
docker exec -i caddy caddy validate --config - --adapter caddyfile < "$stage/after.Caddyfile"
if docker logs --since 10m "$old" 2>&1 | grep -E 'GET /authorize[ ?]| (GET|POST) /login[ ?]|POST /request-access[ ?]' > /dev/null; then
    rm "$stage/before.Caddyfile"
    echo 'Existing sign-in flows are still within their 10-minute session window. No routes changed.'
    exit 3
fi
switched=0
updated=0
restore() {
    local status="$?"
    trap - EXIT
    if [[ "$status" != 0 ]]; then
        if [[ "$updated" == 1 ]]; then dashboard "$stage/dashboard-before.html"; fi
        if [[ "$switched" == 1 ]]; then reload "$stage/before.Caddyfile"; fi
        docker logs --tail 20 "$name" >&2 || true
        docker stop "$name" >/dev/null 2>&1 || true
    fi
    exit "$status"
}
trap restore EXIT
if docker container inspect "$name" >/dev/null 2>&1; then
    [[ "$(docker inspect --format '{{.Config.Image}}' "$name")" == mcpsubstrates-site-auth:20261209-1 ]]
    docker start "$name" >/dev/null
else
    docker run -d --name "$name" --restart unless-stopped --network mcpsubstrates_web \
        --entrypoint python3 --workdir /opt/appearance \
        --env-file /opt/mcpsubstrates/mcpsubstrates/.env \
        -e PYTHONPATH=/app/mcpsubstrates -e DATABASE_URL=sqlite:////data/mcpsubstrates.db \
        -v mcpsubstrates_mcpsubstrates-data:/data \
        --mount "type=bind,source=$stage/app,target=/opt/appearance,readonly" \
        --memory 145m --memory-swap 190m --cpus .35 mcpsubstrates-site-auth:20261209-1 \
        -B -m uvicorn auth_app:app --host 0.0.0.0 --port 8000 >/dev/null
fi
ready=0
for attempt in {1..15}; do
    if docker exec caddy wget -q -O /dev/null -T 8 "http://$name:8000/login" >/dev/null 2>&1; then
        ready=1
        break
    fi
    sleep 2
done
[[ "$ready" == 1 ]]
for path in login request-access; do
    docker exec caddy wget -q -O - -T 10 "http://$name:8000/$path" > "$stage/$path.html"
    grep -Fq '/assets/shell-theme.css' "$stage/$path.html"
    grep -Fq 'class="shell-theme-toggle"' "$stage/$path.html"
    grep -Fq 'name="session"' "$stage/$path.html"
done
docker exec -i mcpsubstrates-drive-picker-dashboard node --check < "$stage/dashboard.js"
docker exec -i mcpsubstrates-drive-picker-dashboard node --check < "$stage/app/shell-theme.js"
cmp -s "$live" "$stage/before.Caddyfile"
if docker logs --since 10m "$old" 2>&1 | grep -E 'GET /authorize[ ?]| (GET|POST) /login[ ?]|POST /request-access[ ?]' > /dev/null; then
    echo 'Existing sign-in flows appeared during staging. No routes changed.'
    exit 3
fi
switched=1
reload "$stage/after.Caddyfile"
"${request[@]}" --fail "$base/.well-known/oauth-authorization-server" | cmp - "$stage/oauth-before.json"
"${request[@]}" --fail "$base/.well-known/oauth-protected-resource/mcp" | cmp - "$stage/resource-before.json"
for path in login request-access; do
    "${request[@]}" --fail "$base/$path" | cmp - "$stage/$path.html"
done
for asset in shell-theme.js shell-theme.css; do
    "${request[@]}" --fail "$base/assets/$asset" | cmp - "$stage/app/$asset"
done
updated=1
dashboard "$stage/dashboard.html"
"${request[@]}" --fail "$base/dashboard" | cmp - "$stage/dashboard.html"
"${request[@]}" --fail "$base/health" >/dev/null
echo 'Themed dashboard, login and access request passed public checks; OAuth discovery matches the previous release.'
