#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 1 || $# -gt 2 ]]; then
    echo "Usage: sudo bash deployment/start-green-check.sh IMAGE [APP_ENV_FILE]" >&2
    exit 2
fi
repo="$(cd "$(dirname "$0")/.." && pwd)"
image="$1"
env_file="$(realpath -e "${2:-$repo/.env}")"
[[ -f "$env_file" ]] || { echo "Missing application env file" >&2; exit 1; }

exec 9>/run/lock/mcpsubstrates-green-check.lock
flock -n 9
project=mcpsubstrates-green-check
existing="$(docker ps -aq --filter "label=com.docker.compose.project=$project")"
if [[ -n "$existing" ]]; then
    echo "Remove the previous green candidate before preparing a fresh snapshot." >&2
    exit 1
fi

expected="$(docker image inspect --format '{{.Id}}' "$image")"
live_data="$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Source}}{{end}}{{end}}' mcpsubstrates)"
[[ -n "$live_data" && -s "$live_data/mcpsubstrates.db" ]] || {
    echo "Could not identify the active MCPSubstrates data mount" >&2
    exit 1
}

docker run --rm --network none --workdir /app/iris --entrypoint node "$expected" \
    -e 'const DB = require("better-sqlite3"); new DB(":memory:").close()'

umask 077
state="$(mktemp -d /var/tmp/mcpsubstrates-green-check.XXXXXXXX)"
mkdir "$state/data"
python3 -B - "$live_data/mcpsubstrates.db" "$state" "$image" "$env_file" <<'PY'
from pathlib import Path
import sqlite3
import sys

source, directory, image, app_env = sys.argv[1:]
state = Path(directory)
with sqlite3.connect(Path(source).as_uri() + "?mode=ro", uri=True) as origin:
    with sqlite3.connect(state / "data" / "mcpsubstrates.db") as snapshot:
        origin.backup(snapshot)
        if snapshot.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise SystemExit("Candidate snapshot failed SQLite quick_check")

variables = {"MCP_GREEN_IMAGE": image, "MCP_GREEN_APP_ENV": app_env, "MCP_GREEN_DATA": state / "data"}
with (state / "compose.env").open("w") as config:
    for key, value in variables.items():
        value = str(value)
        if any(char in value for char in ("'", "\n", "\r")):
            raise SystemExit(f"{key} contains an unsupported character")
        config.write(f"{key}='{value}'\n")
PY

compose=(env -u MCP_GREEN_IMAGE -u MCP_GREEN_APP_ENV -u MCP_GREEN_DATA
    docker compose --project-name "$project" --env-file "$state/compose.env"
    -f "$repo/deployment/compose.green-check.yml")
printf 'Private rehearsal state: %s\n' "$state"
"${compose[@]}" up -d --no-build
candidate="$("${compose[@]}" ps -q green)"
actual="$(docker inspect --format '{{.Image}}' "$candidate")"
if [[ "$actual" != "$expected" ]]; then
    "${compose[@]}" stop green
    echo "Candidate image changed during preparation. Stopped the candidate." >&2
    exit 1
fi
printf 'Private candidate started with image %s. Run the authenticated smoke test.\n' "$actual"
