# MCPSubstrates — Multi-runtime MCP proxy
# Python 3.11 (FastAPI + backend servers) + Node 20 (iris)

FROM python:3.11-slim AS base

# Install Node 20 LTS runtime (iris is a Node MCP server)
# No npm/build-essential needed — node_modules are pre-built and copied in
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl ca-certificates gnupg \
    && mkdir -p /etc/apt/keyrings \
    && curl -fsSL https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key \
       | gpg --dearmor -o /etc/apt/keyrings/nodesource.gpg \
    && echo "deb [signed-by=/etc/apt/keyrings/nodesource.gpg] https://deb.nodesource.com/node_20.x nodistro main" \
       > /etc/apt/sources.list.d/nodesource.list \
    && apt-get update && apt-get install -y --no-install-recommends nodejs \
    && apt-get clean && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# --- Python deps (mcpsubstrates + backend servers) ---
COPY mcpsubstrates/requirements.txt /app/mcpsubstrates/requirements.txt

# All deps (FastAPI + MCP/FastMCP + httpx + pydantic) in one requirements.txt
RUN pip install --no-cache-dir -r /app/mcpsubstrates/requirements.txt

# --- Copy application code ---
# mcpsubstrates (the proxy)
COPY mcpsubstrates/app/ /app/mcpsubstrates/app/
COPY mcpsubstrates/servers.json /app/mcpsubstrates/servers.json

# Backend servers (bundled defaults — host can overlay via volume mount)
COPY forgejo-mcp/forgejo_mcp.py /app/forgejo-mcp/forgejo_mcp.py
COPY github-mcp/github_mcp.py /app/github-mcp/github_mcp.py
COPY obsidian-mcp/obsidian_mcp.py /app/obsidian-mcp/obsidian_mcp.py

# Iris — copy pre-built dist + node_modules (includes native better-sqlite3,
# avoids node-gyp compile which can OOM on 1 GB instances)
COPY iris/dist/ /app/iris/dist/
COPY iris/node_modules/ /app/iris/node_modules/
COPY iris/package.json /app/iris/package.json

# --- Runtime config ---
ENV PYTHONUNBUFFERED=1
ENV DATABASE_URL=sqlite:////data/mcpsubstrates.db

# SQLite DB lives on a volume mount at /data
VOLUME /data

EXPOSE 8000

WORKDIR /app/mcpsubstrates

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
