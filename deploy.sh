#!/usr/bin/env bash
# MCPSubstrates — first deploy on Scaleway STARDUST1-S (Debian Bookworm)
# Run as root on a fresh instance: bash deploy.sh
#
# Prerequisites:
#   - DNS A record: mcpsubstrates.uncletallest-productions.org -> instance IP
#     (Cloudflare DNS-only / grey cloud — Caddy handles TLS)
#   - SSH access as root
#
# What this does:
#   1. Installs Docker + Compose
#   2. Clones the repo (MCP-servers tree from GitHub)
#   3. Creates .env from template (you fill in secrets)
#   4. Builds and starts the containers

set -euo pipefail

DOMAIN="mcpsubstrates.uncletallest-productions.org"
DEPLOY_DIR="/opt/mcpsubstrates"

echo "=== MCPSubstrates Deploy ==="
echo "Target: ${DOMAIN}"
echo ""

# --- 0. DNS check ---
echo "[0/4] Checking DNS..."
# Check both A and AAAA records
RESOLVED_A=$(dig +short A "$DOMAIN" 2>/dev/null || true)
RESOLVED_AAAA=$(dig +short AAAA "$DOMAIN" 2>/dev/null || true)
RESOLVED_IP="${RESOLVED_A:-$RESOLVED_AAAA}"
INSTANCE_IP=$(curl -4 -s ifconfig.me 2>/dev/null || curl -s ifconfig.me 2>/dev/null || hostname -I | awk '{print $1}')

if [ -z "$RESOLVED_IP" ]; then
    echo "  WARNING: ${DOMAIN} does not resolve yet."
    echo "  Create an A record pointing to ${INSTANCE_IP} (DNS-only / grey cloud)"
    echo "  Then re-run this script, or continue and Caddy will retry."
    echo ""
    read -p "  Continue anyway? [y/N] " -n 1 -r
    echo
    [[ $REPLY =~ ^[Yy]$ ]] || exit 1
elif [ "$RESOLVED_IP" != "$INSTANCE_IP" ]; then
    echo "  WARNING: ${DOMAIN} resolves to ${RESOLVED_IP}, but this instance is ${INSTANCE_IP}"
    echo "  Caddy won't get a cert until DNS points here."
    read -p "  Continue anyway? [y/N] " -n 1 -r
    echo
    [[ $REPLY =~ ^[Yy]$ ]] || exit 1
else
    echo "  OK: ${DOMAIN} -> ${RESOLVED_IP}"
fi

# --- 1. Install Docker ---
echo ""
echo "[1/5] Installing Docker..."
if command -v docker &>/dev/null; then
    echo "  Docker already installed: $(docker --version)"
else
    apt-get update -qq
    apt-get install -y -qq ca-certificates curl gnupg lsb-release dnsutils

    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL https://download.docker.com/linux/debian/gpg \
        | gpg --dearmor -o /etc/apt/keyrings/docker.gpg
    chmod a+r /etc/apt/keyrings/docker.gpg

    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] \
        https://download.docker.com/linux/debian $(lsb_release -cs) stable" \
        > /etc/apt/sources.list.d/docker.list

    apt-get update -qq
    apt-get install -y -qq docker-ce docker-ce-cli containerd.io docker-compose-plugin

    systemctl enable docker
    systemctl start docker
    echo "  Installed: $(docker --version)"
fi

# --- 2. Verify staged files ---
echo ""
echo "[2/4] Checking staged server directories..."
MISSING_SERVERS=false
for server in mcpsubstrates forgejo-mcp github-mcp obsidian-mcp iris; do
    if [ ! -d "${DEPLOY_DIR}/${server}" ]; then
        echo "  MISSING: ${DEPLOY_DIR}/${server}"
        MISSING_SERVERS=true
    else
        echo "  OK: ${server}/"
    fi
done

# argus is optional (disabled by default)
if [ -d "${DEPLOY_DIR}/argus" ]; then
    echo "  OK: argus/ (disabled in servers.json)"
fi

if [ "$MISSING_SERVERS" = "true" ]; then
    echo ""
    echo "  Run stage-and-deploy.sh from your local machine to rsync everything first."
    exit 1
fi

# --- 3. Create .env ---
echo ""
echo "[3/4] Setting up environment..."
ENV_FILE="${DEPLOY_DIR}/mcpsubstrates/.env"
if [ -f "$ENV_FILE" ]; then
    echo "  .env exists, skipping (edit manually if needed)"
else
    SECRET=$(openssl rand -hex 32)
    cat > "$ENV_FILE" <<ENVEOF
# MCPSubstrates Production Environment
# Generated $(date -Iseconds)

SECRET_KEY=${SECRET}
ALLOWED_ORIGINS=https://claude.ai,https://${DOMAIN}
DATABASE_URL=sqlite:////data/mcpsubstrates.db

# --- Fill these in ---

# Forgejo
GITEA_URL=
GITEA_TOKEN=

# GitHub
GITHUB_TOKEN=

# Obsidian (only if Obsidian REST API is reachable from this server)
OBSIDIAN_REST_URL=https://127.0.0.1:27124
OBSIDIAN_API_KEY=

# Iris (Google Drive)
GOOGLE_CLIENT_ID=
GOOGLE_CLIENT_SECRET=
GOOGLE_REFRESH_TOKEN=
ENVEOF
    echo "  Created .env with generated SECRET_KEY"
    echo "  >>> EDIT ${ENV_FILE} to add your API tokens <<<"
fi

# --- 4. Build and start ---
echo ""
echo "[4/4] Building and starting containers..."
cd "${DEPLOY_DIR}/mcpsubstrates"

# The docker-compose build context is ../ (parent = DEPLOY_DIR)
# so the sibling server dirs must be at DEPLOY_DIR/forgejo-mcp/ etc.
docker compose build
docker compose up -d

echo ""
echo "=== Deploy complete ==="
echo ""
echo "Services:"
docker compose ps
echo ""
echo "Next steps:"
echo "  1. Edit ${ENV_FILE} — add your API tokens"
echo "  2. Restart: cd ${DEPLOY_DIR}/mcpsubstrates && docker compose restart mcpsubstrates"
echo "  3. Check logs: docker compose logs -f"
echo "  4. Verify: curl https://${DOMAIN}/"
echo ""
echo "Caddy will auto-provision TLS once DNS resolves to this IP."
