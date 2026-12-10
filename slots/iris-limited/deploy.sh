#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
stage="$1"
picker_stage="$2"
mode="$3"
exec 9>/run/lock/mcpsubstrates-color.lock
flock -w 30 9
name=mcpsubstrates-iris-limited-opt-in
image=mcpsubstrates-iris-limited-opt-in:20261209-1
host=mcpsubstrates.uncletallest-productions.org
live="$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/etc/caddy/Caddyfile"}}{{.Source}}{{end}}{{end}}' caddy)"
request=(curl --silent --show-error --max-time 24 --resolve "$host:443:127.0.0.1")
base="https://$host"

reload() {
    cat "$1" > "$live"
    docker exec -i caddy caddy reload --config - --adapter caddyfile < "$1"
}
old_health() {
    "${request[@]}" --fail "$base/health" >/dev/null
    "${request[@]}" --fail -D - -o /dev/null "$base/dashboard" |
        tr -d '\r' | awk 'tolower($0)=="x-iris-drive-picker: pilot" {found=1} END { exit !found }'
}
live_health() {
    "${request[@]}" --fail "$base/health" >/dev/null
    for file in dashboard.html site.css shell-theme.css iris-drive-picker.js; do
        endpoint="/assets/$file"
        if [[ "$file" == dashboard.html ]]; then endpoint="/dashboard"; fi
        "${request[@]}" --fail "$base$endpoint" | cmp - "$stage/$file"
    done
    local status
    "${request[@]}" --fail "$base/.well-known/oauth-protected-resource" > "$stage/resource-root.json"
    "${request[@]}" --fail "$base/.well-known/oauth-protected-resource/mcp" | cmp - "$stage/resource-root.json"
    status="$("${request[@]}" -o /dev/null -w '%{http_code}' "$base/servers/iris/picker/config")"
    [[ "$status" == 401 ]]
    status="$("${request[@]}" -o /dev/null -w '%{http_code}' "$base/servers/iris/oauth/start?token=invalid-release-probe")"
    [[ "$status" == 401 ]]
}

if [[ "$mode" == rollback ]]; then
    cmp -s "$live" "$stage/opt-in.Caddyfile"
    reload "$stage/before.Caddyfile"
    old_health
    echo 'Previous Picker and OAuth routes reverified.'
    exit
fi

if [[ "$mode" == stage ]]; then
    old_health
    if [[ ! -f "$stage/before.Caddyfile" ]]; then
        cp -p "$live" "$stage/before.Caddyfile"
    fi
    cmp -s "$live" "$stage/before.Caddyfile"
    python3 - "$stage" "$name" <<'PY'
from pathlib import Path
import sys
stage, candidate = Path(sys.argv[1]), sys.argv[2]
baseline = (stage / "before.Caddyfile").read_text()
replacements = {
    "reverse_proxy mcpsubstrates-drive-file-pilot:8000": (2, f"reverse_proxy {candidate}:8000"),
    "reverse_proxy mcpsubstrates-drive-picker-dashboard:8000": (1, f"reverse_proxy {candidate}:8000"),
    "header X-Iris-Drive-Picker pilot": (1, "header X-Iris-Drive-Picker limited-opt-in"),
    "@irisPicker path /dashboard /assets/iris-drive-picker.js /servers/iris/picker/*":
        (1, "@irisPicker path /dashboard /assets/iris-drive-picker.js /assets/site.css /assets/shell-theme.css /servers/iris/picker/*"),
}
configuration = baseline
for old, (count, new) in replacements.items():
    assert configuration.count(old) == count, old
    configuration = configuration.replace(old, new)
route = "\troute {\n"
assert configuration.count(route) == 1
# Let the existing auth route serve the same resource metadata at the root URL.
gemini_alias = """\t\t@rootResourceMetadata path /.well-known/oauth-protected-resource
\t\trewrite @rootResourceMetadata /.well-known/oauth-protected-resource/mcp
"""
configuration = configuration.replace(route, route + gemini_alias, 1)
(stage / "opt-in.Caddyfile").write_text(configuration)
PY
    docker exec -i caddy caddy validate --config - --adapter caddyfile < "$stage/opt-in.Caddyfile"
    if docker container inspect "$name" >/dev/null 2>&1; then
        [[ "$(docker inspect --format '{{.Config.Image}}' "$name")" == "$image" ]]
        docker start "$name" >/dev/null
    else
        docker run -d --name "$name" --restart unless-stopped --network mcpsubstrates_web \
            --entrypoint python3 --workdir /opt/iris-limited \
            --env-file /opt/mcpsubstrates/mcpsubstrates/.env --env-file "$picker_stage/picker.env" \
            -e PYTHONPATH=/app/mcpsubstrates -e DATABASE_URL=sqlite:////data/mcpsubstrates.db \
            -e IRIS_DRIVE_PICKER_APP_ID=349122151161 -e IRIS_LIMITED_OPT_IN_ADMIN_ONLY=1 \
            -v mcpsubstrates_mcpsubstrates-data:/data --memory 156m --memory-swap 210m --cpus .4 "$image" \
            -B -m uvicorn picker_app:app --host 0.0.0.0 --port 8000 --no-access-log >/dev/null
    fi
    ready=0
    for attempt in {1..16}; do
        response="$(docker exec caddy wget -S -O /dev/null -T 8 "http://$name:8000/servers/iris/picker/config" 2>&1 || true)"
        if [[ "$response" == *"HTTP/1.1 401 Unauthorized"* ]]; then ready=1; break; fi
        sleep 2
    done
    if [[ "$ready" != 1 ]]; then
        docker stop "$name" >/dev/null
        exit 1
    fi
    docker exec caddy wget -q -O - -T 10 "http://$name:8000/dashboard" | cmp - "$stage/dashboard.html"
    echo 'Administrator-only opt-in candidate is ready on the private route.'
    exit
fi

[[ "$mode" == promote ]]
cmp -s "$live" "$stage/before.Caddyfile"
[[ "$(docker inspect --format '{{.State.Status}}' "$name")" == running ]]
if docker exec "$name" python3 -B -c '
from app.database import GoogleFeatureConsent, SessionLocal
import time
with SessionLocal() as db:
    raise SystemExit(0 if db.query(GoogleFeatureConsent).filter(GoogleFeatureConsent.expires_at > int(time.time())).first() else 1)
'; then
    echo 'Google consent is in progress. Let the active authorization finish before switching.'
    exit 3
else
    status="$?"
    [[ "$status" == 1 ]]
fi
restore() {
    trap - ERR
    reload "$stage/before.Caddyfile"
    old_health
}
trap restore ERR
reload "$stage/opt-in.Caddyfile"
live_health
trap - ERR
echo 'Admin-only opt-in passed live smoke checks.'
