#!/usr/bin/env bash
# Stage MCP server directories to the deploy host, then optionally run deploy.sh.
#
# RETIRED FOR RELEASES (2026-12-10): releases go through deployment/deploy-hub-fold.sh, see docs/DEPLOY.md.
# Keep this only for seeding a fresh host's source tree.
#
# SAFETY MODEL (rewritten 2026-09-10 after this script's --delete very likely destroyed
# the iris sheets tools -- see domain1-mcpsubstrates-rehome-2026-09-10.md):
#
#   1. DRY RUN BY DEFAULT.        Nothing transfers without --apply.
#   2. NEVER DELETES BY DEFAULT.  Pruning requires --prune AND a typed confirmation.
#   3. NEWER-ON-REMOTE WINS.      rsync --update: a file newer on the host is never
#                                 overwritten by an older local copy. This is the specific
#                                 guard against "stale local tree clobbers live work."
#   4. BACKS UP BEFORE MUTATING.  --apply tars the remote tree first.
#   5. DOES NOT AUTO-DEPLOY.      deploy.sh only runs with --deploy.
#
# Usage:
#   DEPLOY_HOST=root@1.2.3.4 bash mcpsubstrates/stage-and-deploy.sh              # preview
#   DEPLOY_HOST=root@1.2.3.4 bash mcpsubstrates/stage-and-deploy.sh --apply
#   DEPLOY_HOST=root@1.2.3.4 bash mcpsubstrates/stage-and-deploy.sh --apply --deploy
#   ... --apply --prune          # also remove remote files absent locally (asks first)
#   ... --apply --force-older    # allow older local files to overwrite newer remote ones

set -euo pipefail

# 51.15.89.94 was the Scaleway box, decommissioned 2026-09-11. No default on purpose.
DEPLOY_HOST="${DEPLOY_HOST:?set DEPLOY_HOST=root@<host> (old Scaleway default is gone)}"

# Must match deploy.sh's DEPLOY_DIR.
REMOTE_DIR="${REMOTE_DIR:-/opt/mcpsubstrates}"

APPLY=no; PRUNE=no; RUN_DEPLOY=no; FORCE_OLDER=no
for arg in "$@"; do
  case "$arg" in
    --apply)       APPLY=yes ;;
    --prune)       PRUNE=yes ;;
    --deploy)      RUN_DEPLOY=yes ;;
    --force-older) FORCE_OLDER=yes ;;
    -h|--help)     sed -n '2,26p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done

# GCP hosts are reached with the key `gcloud compute ssh` generated
# (~/.ssh/google_compute_engine), NOT your default identity -- plain ssh/rsync will get
# "Permission denied (publickey)" without it. Either add a Host entry to ~/.ssh/config
# (preferred, fixes ssh/scp/rsync at once) or set SSH_KEY here:
#   SSH_KEY=~/.ssh/google_compute_engine DEPLOY_HOST=tallest@... bash ...
SSH_KEY="${SSH_KEY-}"
SSH=(ssh); [[ -n "$SSH_KEY" ]] && SSH=(ssh -i "$SSH_KEY")

# GCP (and most hardened images) refuse root SSH -- you connect as a normal user and
# escalate. If DEPLOY_HOST isn't root@, run the privileged half through sudo:
#   - rsync via --rsync-path so the RECEIVING side can write under /opt
#   - tar / deploy.sh likewise
# GCP's google-sudoers group is passwordless by default, so this needs no prompt.
# Override with REMOTE_SUDO= (empty) if the target user already owns REMOTE_DIR.
_remote_user="${DEPLOY_HOST%@*}"
if [[ "$_remote_user" == "$DEPLOY_HOST" || "$_remote_user" == "root" ]]; then
  REMOTE_SUDO="${REMOTE_SUDO-}"
else
  REMOTE_SUDO="${REMOTE_SUDO-sudo }"
fi

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
MCP_SERVERS_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
SERVERS=(mcpsubstrates forgejo-mcp github-mcp obsidian-mcp iris argus)

# .env / .git / *.db are excluded, so rsync also protects them from --delete.
# node_modules and dist are NOT excluded: the Dockerfile COPYs both at build time.
EXCLUDES=(
  --exclude '__pycache__' --exclude '*.pyc'
  --exclude '.git'        --exclude '.env' --exclude '.env.*'
  --exclude '*.db'        --exclude '*.db-journal' --exclude '*.db-wal'
  --exclude '.nfs*'       --exclude 'venv/' --exclude '.venv/'
)

# --no-o/--no-g: do NOT sync owner/group. Local files are tallest:tallest, the host's are
# tallest:google-sudoers, so -a's default -o/-g flags every one of ~7600 files as "changed"
# for a group bit alone -- burying the handful of real content changes. Ownership is
# irrelevant here: the Dockerfile just COPYs these into the image.
RSYNC=(rsync -az --no-o --no-g --itemize-changes --human-readable "${EXCLUDES[@]}")
[[ -n "$SSH_KEY" ]]        && RSYNC+=(-e "ssh -i ${SSH_KEY}")
[[ -n "$REMOTE_SUDO" ]]    && RSYNC+=(--rsync-path="${REMOTE_SUDO}rsync")
[[ "$FORCE_OLDER" == no ]] && RSYNC+=(--update)
[[ "$PRUNE"       == yes ]] && RSYNC+=(--delete)

echo "=== Stage MCP servers ==="
echo "Source : ${MCP_SERVERS_DIR}"
echo "Target : ${DEPLOY_HOST}:${REMOTE_DIR}"
echo "Mode   : $([[ $APPLY == yes ]] && echo APPLY || echo 'DRY RUN (pass --apply to transfer)')"
echo "Prune  : ${PRUNE}    Newer-remote-wins: $([[ $FORCE_OLDER == no ]] && echo yes || echo 'NO (--force-older)')"
echo ""

for dir in "${SERVERS[@]}"; do
  [[ -d "${MCP_SERVERS_DIR}/${dir}" ]] || { echo "ERROR: missing ${MCP_SERVERS_DIR}/${dir}"; exit 1; }
done

# --- 0. Preflight: rsync must exist on BOTH ends ----------------------------
# Debian's minimal cloud images (GCP included) do not ship rsync. Without this check
# the failure surfaces as "rsync error: protocol data stream (code 12)", which reads
# like a transport bug rather than a missing package.
if ! "${SSH[@]}" "$DEPLOY_HOST" 'command -v rsync >/dev/null 2>&1'; then
  echo "ERROR: rsync is not installed on ${DEPLOY_HOST}."
  echo "  Fix:  ssh ${DEPLOY_HOST} '${REMOTE_SUDO}apt-get update && ${REMOTE_SUDO}apt-get install -y rsync'"
  exit 1
fi

# --- 1. Always preview first, whatever the mode -----------------------------
echo "[1/4] Previewing changes..."
PREVIEW="$(mktemp)"; trap 'rm -f "$PREVIEW"' EXIT
for dir in "${SERVERS[@]}"; do
  "${RSYNC[@]}" --dry-run \
    "${MCP_SERVERS_DIR}/${dir}/" "${DEPLOY_HOST}:${REMOTE_DIR}/${dir}/" \
    | sed "s|^|  ${dir}/ |" >> "$PREVIEW"
done

DELETIONS="$(grep -c '^\s*[^ ]*/ \*deleting' "$PREVIEW" || true)"
CHANGES="$(grep -vc '^\s*[^ ]*/ \*deleting' "$PREVIEW" || true)"

if [[ ! -s "$PREVIEW" ]]; then
  echo "  Nothing to do -- remote already matches."; exit 0
fi
sed -n '1,200p' "$PREVIEW"
[[ "$(wc -l < "$PREVIEW")" -gt 200 ]] && echo "  ... $(( $(wc -l < "$PREVIEW") - 200 )) more lines"
echo ""
echo "  ${CHANGES} file(s) to send, ${DELETIONS} to DELETE."

# --- 2. Deletions need eyes on them, every time -----------------------------
if [[ "${DELETIONS}" -gt 0 ]]; then
  echo ""
  echo "  !!! These remote files exist ONLY on the host and would be REMOVED:"
  grep '\*deleting' "$PREVIEW" | sed 's/^/    /'
  echo ""
  echo "  This is exactly how the iris sheets tools were lost. Anything listed above that"
  echo "  you did not deliberately delete locally is live work that exists nowhere else."
fi

if [[ "$APPLY" != yes ]]; then
  echo ""
  echo "DRY RUN -- nothing changed. Re-run with --apply to transfer."
  exit 0
fi

if [[ "${DELETIONS}" -gt 0 ]]; then
  echo ""
  read -r -p "  Type DELETE to confirm removing those ${DELETIONS} file(s): " reply
  [[ "$reply" == "DELETE" ]] || { echo "  Aborted."; exit 1; }
fi

# --- 3. Back up the remote tree before touching it --------------------------
STAMP="$(date +%Y%m%d-%H%M%S)"
echo ""
echo "[2/4] Backing up ${REMOTE_DIR} on the host..."
"${SSH[@]}" "$DEPLOY_HOST" "${REMOTE_SUDO}tar czf \$HOME/pre-stage-${STAMP}.tar.gz \
  -C \$(dirname ${REMOTE_DIR}) \$(basename ${REMOTE_DIR}) \
  && ls -lh \$HOME/pre-stage-${STAMP}.tar.gz"

# --- 4. Transfer ------------------------------------------------------------
echo ""
echo "[3/4] Staging..."
for dir in "${SERVERS[@]}"; do
  echo "  ${dir}/"
  "${RSYNC[@]}" "${MCP_SERVERS_DIR}/${dir}/" "${DEPLOY_HOST}:${REMOTE_DIR}/${dir}/"
done

echo ""
echo "[4/4] Deploy..."
if [[ "$RUN_DEPLOY" == yes ]]; then
  "${SSH[@]}" -t "$DEPLOY_HOST" "cd ${REMOTE_DIR}/mcpsubstrates && ${REMOTE_SUDO}bash deploy.sh"
else
  echo "  Skipped (pass --deploy to run it). To deploy by hand:"
  echo "    ssh ${DEPLOY_HOST} 'cd ${REMOTE_DIR}/mcpsubstrates && ${REMOTE_SUDO}docker compose build && ${REMOTE_SUDO}docker compose up -d'"
fi

echo ""
echo "Done. Rollback if needed:"
echo "  ssh ${DEPLOY_HOST} '${REMOTE_SUDO}tar xzf \$HOME/pre-stage-${STAMP}.tar.gz -C \$(dirname ${REMOTE_DIR})'"
