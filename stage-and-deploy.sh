#!/usr/bin/env bash
# Stage all MCP server directories to STARDUST1-S and run deploy.
# Run this from any machine with access to the Substrate tree.
#
# Usage:
#   cd ~/Datasets/Substrate/tools/external-tools/MCP-servers
#   bash mcpsubstrates/stage-and-deploy.sh
#
# Or with a custom host:
#   DEPLOY_HOST=root@51.15.89.94 bash mcpsubstrates/stage-and-deploy.sh

set -euo pipefail

# NOTE 2026-09-10: 51.15.89.94 was the Scaleway box, decommissioned in the shutdown.
# Set DEPLOY_HOST explicitly until the replacement's IP is baked in here.
DEPLOY_HOST="${DEPLOY_HOST:?set DEPLOY_HOST=root@<new-host-ip> (old Scaleway box is gone)}"
REMOTE_DIR="/opt/mcp-servers"   # renamed from /opt/mcpsubstrates, see deploy.sh

# Resolve the MCP-servers directory (parent of this script)
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
MCP_SERVERS_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

echo "=== MCPSubstrates Stage & Deploy ==="
echo "Source:  ${MCP_SERVERS_DIR}"
echo "Target:  ${DEPLOY_HOST}:${REMOTE_DIR}"
echo ""

# Verify source dirs exist
SERVERS=(mcpsubstrates forgejo-mcp github-mcp obsidian-mcp iris argus)
for dir in "${SERVERS[@]}"; do
    if [ ! -d "${MCP_SERVERS_DIR}/${dir}" ]; then
        echo "ERROR: ${MCP_SERVERS_DIR}/${dir} not found"
        exit 1
    fi
done
echo "All source directories found."

# Create remote dir
echo ""
echo "[1/3] Preparing remote directory..."
ssh "$DEPLOY_HOST" "mkdir -p ${REMOTE_DIR}"

# Stage files via rsync (faster than scp, skips unchanged files)
echo ""
echo "[2/3] Staging files to ${DEPLOY_HOST}:${REMOTE_DIR}/ ..."

for dir in "${SERVERS[@]}"; do
    echo "  ${dir}/ ..."
    rsync -az --delete \
        --exclude '__pycache__' \
        --exclude '*.pyc' \
        --exclude '.git' \
        --exclude '.env' \
        --exclude '.env.*' \
        --exclude '*.db' \
        --exclude '*.db-journal' \
        --exclude '.nfs*' \
        --exclude 'venv/' \
        --exclude '.venv/' \
        "${MCP_SERVERS_DIR}/${dir}/" \
        "${DEPLOY_HOST}:${REMOTE_DIR}/${dir}/"
done

echo ""
echo "Staged $(echo "${SERVERS[@]}" | wc -w) directories."

# Run deploy
echo ""
echo "[3/3] Running deploy on remote..."
ssh -t "$DEPLOY_HOST" "cd ${REMOTE_DIR}/mcpsubstrates && bash deploy.sh"
