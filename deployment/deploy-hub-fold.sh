#!/usr/bin/env bash
# Deploy the folded hub (one app container) and serve the public site from Caddy.
#
# Usage, on the GCP host, as root:
#   deploy-hub-fold.sh stage   <commit> <stage-dir>   build + start beside live, private checks, write configs
#   deploy-hub-fold.sh promote <commit> <stage-dir>   switch Caddy to the hub; live checks; auto-restore on failure
#   deploy-hub-fold.sh retire  <commit> <stage-dir>   stop (never remove) the containers the hub replaced
#   deploy-hub-fold.sh rollback <commit> <stage-dir>  start the old containers again and restore the old routes
#
# <stage-dir> must contain app.tar (git archive <commit> app) and site.tar (interim site files, see README there).
# Optional: iris.tar (Iris's compiled dist/, see docs/DEPLOY.md). Then EXPECTED_IRIS_CHANGES lists the dist/*.js files
# (relative to dist/, e.g. "tools/calendar-tools.js") this release changes; any other difference from live stops staging.
# Nothing here prints secret values. The hub's environment is copied from the running hub container into a
# root-only file in <stage-dir>.
set -Eeuo pipefail
umask 077

mode="${1:?mode}"; commit="${2:?commit}"; stage="${3:?stage dir}"
[[ "$commit" =~ ^[0-9a-f]{7,40}$ ]] || { echo "commit must be a hex id"; exit 2; }
[[ -d "$stage" ]] || { echo "no stage dir $stage"; exit 2; }

host=mcpsubstrates.uncletallest-productions.org
image="mcpsubstrates-hub:$commit"
hub="mcpsubstrates-hub-$commit"                     # each release gets its own container name: zero-downtime switch
# The container Caddy routes to now is the build base and the one this release replaces. Set at stage, then read.
if [[ -s "$stage/base_container" ]]; then base_container="$(cat "$stage/base_container")"
else base_container="${BASE_CONTAINER:-$(docker ps --format '{{.Names}}' | grep -E '^mcpsubstrates-hub(-[0-9a-f]+)?$' | head -1)}"
     base_container="${base_container:-mcpsubstrates-website-theme}"; fi
[[ "$base_container" != "$hub" ]] || { echo "this commit is already the live hub"; exit 2; }
# First fold release only: the side containers it replaced (already stopped afterwards; harmless to list).
legacy=(mcpsubstrates-website-theme mcpsubstrates-account-appearance mcpsubstrates-site-auth
        mcpsubstrates-iris-limited-opt-in mcpsubstrates-drive-file-pilot mcpsubstrates-drive-picker-dashboard)
# app/ files this release is expected to change relative to the base. Anything else differing stops staging.
# Override per release: EXPECTED_CHANGES="mcp_transport.py" deploy-hub-fold.sh stage ...
expected_changes=" ${EXPECTED_CHANGES:-main.py login.py google_oauth.py google_scopes.py limited_drive.py iris_picker.py} "
expected_iris_changes=" ${EXPECTED_IRIS_CHANGES:-} "

exec 9>/run/lock/mcpsubstrates-color.lock
flock -w 30 9

live="$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/etc/caddy/Caddyfile"}}{{.Source}}{{end}}{{end}}' caddy)"
test -f "$live"
request=(curl --silent --show-error --max-time 25 --resolve "$host:443:127.0.0.1")
base="https://$host"

reload() { cat "$1" > "$live"; docker exec -i caddy caddy reload --config - --adapter caddyfile < "$1"; }
in_hub() { docker exec -i "$hub" "$@"; }
caddy_data() {  # where the caddy-data volume is mounted inside the caddy container
    docker inspect caddy --format '{{range .Mounts}}{{if eq .Type "volume"}}{{println .Destination}}{{end}}{{end}}' |
        while read -r d; do docker exec caddy test -d "$d/caddy" && { echo "$d"; break; }; done
}

private_checks() {  # against the hub directly, from inside the caddy container (same network)
    local u="http://$hub:8000"
    docker exec caddy wget -q -O /dev/null -T 10 "$u/health"
    docker exec caddy wget -q -O - -T 10 "$u/dashboard" | grep -q 'iris-drive-picker.js'
    docker exec caddy wget -q -O - -T 10 "$u/assets/iris-drive-picker.js" | grep -q irisPreparedFileIds
    docker exec caddy wget -q -O - -T 10 "$u/login" | grep -q shell-theme-toggle
    local r; r="$(docker exec caddy wget -S -O /dev/null -T 10 "$u/servers/iris/picker/config" 2>&1 || true)"
    [[ "$r" == *" 401 "* || "$r" == *"401 Unauthorized"* ]]
}

live_checks() {
    "${request[@]}" --fail "$base/health" >/dev/null
    "${request[@]}" --fail -D - -o /dev/null "$base/dashboard" | tr -d '\r' | grep -qi "^x-mcpsubstrates-color: hub-$commit"
    "${request[@]}" --fail "$base/dashboard" | grep -q 'iris-drive-picker.js'
    "${request[@]}" --fail "$base/login" | grep -q shell-theme-toggle
    "${request[@]}" --fail -H 'Accept: text/html' "$base/" | grep -qi '<html'
    "${request[@]}" --fail "$base/" | grep -q '"platform"'                     # API clients still get JSON
    "${request[@]}" --fail -o /dev/null "$base/assets/site.css"
    "${request[@]}" --fail -o /dev/null "$base/privacy"
    "${request[@]}" --fail -o /dev/null "$base/.well-known/oauth-protected-resource"
    local s; s="$("${request[@]}" -o /dev/null -w '%{http_code}' "$base/servers/iris/picker/config")"; [[ "$s" == 401 ]]
}

write_caddyfile() {
    local data="$1"
    cat > "$stage/hub.Caddyfile" <<EOF
$host {
	route {
		@rootResourceMetadata path /.well-known/oauth-protected-resource
		rewrite @rootResourceMetadata /.well-known/oauth-protected-resource/mcp

		# Public site (MoAS's mcpsubstrates-site; interim copy until it has a tagged release)
		@siteHome {
			path /
			header Accept *text/html*
		}
		handle @siteHome {
			root * $data/site
			rewrite * /index.html
			file_server
		}
		@siteFiles path /privacy /favicon.ico /assets/site.css /assets/theme.js /assets/site-banner-light.svg /assets/banner-dark.svg /assets/favicon.png
		handle @siteFiles {
			root * $data/site
			rewrite /privacy /privacy.html
			rewrite /favicon.ico /assets/favicon.png
			file_server
		}

		# Everything else: the hub (MCP, OAuth, dashboard, Picker, Google consent)
		handle {
			header X-MCPSubstrates-Color hub-$commit
			reverse_proxy $hub:8000 {
				stream_close_delay 5m
			}
		}
	}
}
EOF
}

case "$mode" in
stage)
    test -s "$stage/app.tar" && test -s "$stage/site.tar"
    echo "$base_container" > "$stage/base_container"
    echo "base container (replaced by this release): $base_container"
    echo "== memory before"; free -m
    base_image="$(docker inspect --format '{{.Config.Image}}' "$base_container")"
    echo "base image: $base_image"

    # 1. Compare the live hub's app/ with the commit's app/ before building anything.
    rm -rf "$stage/new" "$stage/old"; mkdir -p "$stage/new" "$stage/old"
    tar -xf "$stage/app.tar" -C "$stage/new"
    docker cp "$base_container:/app/mcpsubstrates/app/." "$stage/old/"
    unexpected=""
    for n in $( (cd "$stage/old" && ls -- *.py; cd "$stage/new/app" && ls -- *.py) | sort -u ); do
        if ! cmp -s "$stage/old/$n" "$stage/new/app/$n"; then
            if [[ "$expected_changes" == *" $n "* ]]; then echo "changes (expected): $n"; else unexpected+=" $n"; fi
        fi
    done
    if [[ -n "$unexpected" ]]; then
        echo "STOP: these app/ files differ from the live hub and are not part of the fold:$unexpected"
        echo "Diff them ($stage/old vs $stage/new/app) and add them to the branch or to expected_changes first."
        exit 4
    fi

    # 1b. Optional Iris overlay: same rule for Iris's compiled JavaScript.
    iris_copy=""
    if [[ -s "$stage/iris.tar" ]]; then
        rm -rf "$stage/new-iris" "$stage/old-iris"; mkdir -p "$stage/new-iris" "$stage/old-iris"
        tar -xf "$stage/iris.tar" -C "$stage/new-iris"
        test -f "$stage/new-iris/dist/index.js"
        docker cp "$base_container:/app/iris/dist/." "$stage/old-iris/"
        unexpected=""
        for n in $( (cd "$stage/old-iris" && find . -name '*.js'; cd "$stage/new-iris/dist" && find . -name '*.js') |
                    sed 's|^\./||' | sort -u ); do
            if ! cmp -s "$stage/old-iris/$n" "$stage/new-iris/dist/$n"; then
                if [[ "$expected_iris_changes" == *" $n "* ]]; then echo "iris changes (expected): $n"
                else unexpected+=" $n"; fi
            fi
        done
        if [[ -n "$unexpected" ]]; then
            echo "STOP: these Iris dist files differ from the live hub and are not expected:$unexpected"
            echo "Diff them ($stage/old-iris vs $stage/new-iris/dist); the Iris repo may be behind what is live."
            exit 4
        fi
        iris_copy="COPY new-iris/dist/ /app/iris/dist/"
    fi

    # 2. Overlay build: live hub image + the commit's app/.
    cat > "$stage/Dockerfile.hub" <<EOF
FROM $base_image
COPY new/app/ /app/mcpsubstrates/app/
$iris_copy
RUN python3 -m py_compile /app/mcpsubstrates/app/main.py /app/mcpsubstrates/app/iris_picker.py \
    /app/mcpsubstrates/app/google_oauth.py /app/mcpsubstrates/app/limited_drive.py
LABEL org.opencontainers.image.revision=$commit
EOF
    docker build -q -t "$image" -f "$stage/Dockerfile.hub" "$stage"

    # 3. Environment: the live hub's, plus the Picker settings from the opt-in container, plus the allow-list.
    docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$base_container" |
        grep -Ev '^(PATH|LANG|GPG_KEY|PYTHON_VERSION|PYTHON_SHA256|HOME|HOSTNAME)=' > "$stage/hub.env"
    if grep -q '^IRIS_DRIVE_PICKER_KEY=' "$stage/hub.env"; then
        echo "Picker settings carried over from $base_container"
    else
        docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' mcpsubstrates-iris-limited-opt-in |
            grep -E '^(IRIS_DRIVE_PICKER_KEY|IRIS_DRIVE_PICKER_APP_ID|IRIS_LIMITED_OPT_IN_ADMIN_ONLY)=' >> "$stage/hub.env"
    fi
    if grep -q '^IRIS_BROAD_DRIVE_USERS=' "$stage/hub.env"; then
        allow="$(sed -n 's/^IRIS_BROAD_DRIVE_USERS=//p' "$stage/hub.env")"
        echo "== full-Drive allow-list carried over unchanged: $allow"
    else   # first fold release: grandfather the non-admin users that exist now
        allow="$(docker run --rm --env-file "$stage/hub.env" -v mcpsubstrates_mcpsubstrates-data:/data "$image" python3 -B -c '
from app.database import SessionLocal, User
with SessionLocal() as db:
    print(",".join(sorted(u.email for u in db.query(User) if u.email and not u.is_admin)))')"
        echo "IRIS_BROAD_DRIVE_USERS=$allow" >> "$stage/hub.env"
        echo "== full-Drive allow-list (existing non-admin hub users; admins are always allowed): $allow"
    fi
    grep -c . "$stage/hub.env" | xargs echo "env entries:"

    # 4. Start the hub beside the live containers (no route yet).
    docker rm -f "$hub" >/dev/null 2>&1 || true
    docker run -d --name "$hub" --restart unless-stopped --network mcpsubstrates_web \
        --env-file "$stage/hub.env" -v mcpsubstrates_mcpsubstrates-data:/data \
        --memory 320m --memory-swap 384m --cpus .5 "$image" \
        uvicorn app.main:app --host 0.0.0.0 --port 8000 >/dev/null
    for i in $(seq 1 45); do
        docker exec caddy wget -q -O /dev/null -T 5 "http://$hub:8000/health" 2>/dev/null && break; sleep 2
    done
    private_checks
    # Iris loads and lists its tools inside the new container (catches a broken dist before any route changes).
    docker exec "$hub" node -e "import('/app/iris/dist/backends/registry.js').then(m => { const t = m.allTools().map(x => x.name); console.log('iris tools:', t.length, t.filter(n => n.startsWith('iris_calendar_')).join(' ')); })"
    echo "private checks passed"

    # 5. Site files into the caddy-data volume, and the new Caddyfile.
    data="$(caddy_data)"; test -n "$data"
    docker exec caddy rm -rf "$data/site.next"; docker exec caddy mkdir -p "$data/site.next"
    docker exec -i caddy tar -xf - -C "$data/site.next" < "$stage/site.tar"
    docker exec caddy sh -c "rm -rf '$data/site.prev'; [ -d '$data/site' ] && mv '$data/site' '$data/site.prev'; mv '$data/site.next' '$data/site'"
    docker exec caddy test -f "$data/site/index.html"
    write_caddyfile "$data"
    docker exec -i caddy caddy validate --config - --adapter caddyfile < "$stage/hub.Caddyfile" >/dev/null
    cp -p "$live" "$stage/before.Caddyfile"
    echo "== memory after"; free -m
    echo "STAGED: hub $image is running privately. Review the allow-list above, then run promote."
    ;;

promote)
    test -s "$stage/hub.Caddyfile" && test -s "$stage/before.Caddyfile"
    cmp -s "$live" "$stage/before.Caddyfile" || { echo "live Caddyfile changed since stage; re-run stage"; exit 3; }
    [[ "$(docker inspect --format '{{.State.Status}}' "$hub")" == running ]]
    private_checks
    if in_hub python3 -B -c '
import time
from app.database import GoogleFeatureConsent, SessionLocal
with SessionLocal() as db:
    raise SystemExit(0 if db.query(GoogleFeatureConsent).filter(GoogleFeatureConsent.expires_at > int(time.time())).first() else 1)'
    then echo "A Google consent is in progress. Let it finish (10 min max), then promote again."; exit 3
    else st=$?; [[ $st == 1 ]]; fi
    restore() { trap - ERR; echo "live checks FAILED: restoring previous routes"; reload "$stage/before.Caddyfile"; exit 5; }
    trap restore ERR
    reload "$stage/hub.Caddyfile"
    sleep 2
    live_checks
    trap - ERR
    echo "PROMOTED: hub-$commit is live. Watch it, then run retire to free memory."
    ;;

retire)
    cmp -s "$live" "$stage/hub.Caddyfile" || { echo "hub routes are not live; refusing"; exit 3; }
    for c in "$base_container" "${legacy[@]}"; do
        if grep -q "$c:8000" "$live"; then echo "KEEP $c (still routed)"; continue; fi
        [[ "$(docker inspect --format '{{.State.Running}}' "$c" 2>/dev/null)" == true ]] && docker stop --time 10 "$c" >/dev/null && echo "stopped $c"
    done
    free -m
    ;;

rollback)
    test -s "$stage/before.Caddyfile"
    # Restart whatever before.Caddyfile routes to (the previous release), then restore its routes.
    for c in $(grep -oE 'reverse_proxy [a-z0-9-]+:8000' "$stage/before.Caddyfile" | awk '{print $2}' | cut -d: -f1 | sort -u); do
        docker start "$c" >/dev/null && echo "started $c"
    done
    for i in $(seq 1 30); do
        docker exec caddy wget -q -O /dev/null -T 5 "http://$base_container:8000/health" 2>/dev/null && break; sleep 2
    done
    sleep 5
    reload "$stage/before.Caddyfile"
    sleep 2
    "${request[@]}" --fail "$base/health" >/dev/null
    "${request[@]}" --fail -o /dev/null "$base/dashboard"
    echo "ROLLED BACK to the previous containers and routes. The hub container is left running for diagnosis."
    ;;
*) echo "unknown mode $mode"; exit 2 ;;
esac
