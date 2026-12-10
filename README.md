---
author: Vector (Dom1)
copyright: © 2026 Jerry Jackson. All rights reserved.
version: v0.2.0
created: 2026-03-18
last_updated: 2026-12-08
status: active
catalog_priority: medium
catalog_desc: MCPSubstrates overview and entry point for server setup, testing, and production readiness.
---
# MCPSubstrates

**MCP servers across substrates**

MCPSubstrates hosts Model Context Protocol (MCP) servers behind one authenticated connector. Users sign in to the hub and connect the accounts needed for each service.

## Connect

- [MCP connector](https://mcpsubstrates.uncletallest-productions.org/mcp)
- [Account dashboard](https://mcpsubstrates.uncletallest-productions.org/dashboard)

## Configured servers

Each guide covers credentials, a read-only smoke test, and rollout checks.

| Server | Tools |
|---|---|
| [Iris](docs/servers/iris.md) | Google Drive and Sheets |
| [Forgejo](docs/servers/forgejo.md) | Forgejo and Gitea repositories |
| [GitHub](docs/servers/github.md) | GitHub repositories |
| [Obsidian](docs/servers/obsidian.md) | Vaults via the Obsidian Local REST API |
| [Argus](docs/servers/argus.md) | Restricted filesystem access |

Use the [testing and production guide](docs/TESTING-TO-PRODUCTION.md) for tester enrollment and release verification.

## Features

- OAuth 2.0 authentication
- MCP Streamable HTTP transport
- Multi-server proxy architecture
- Per-user server enablement
- Production HTTPS hosting

## Architecture

MCPSubstrates acts as a proxy server that routes tool calls to appropriate MCP servers based on tool naming conventions. Users authenticate once via OAuth and can enable/disable specific servers.

```
Claude.ai
  ↓ [Custom connector: https://mcpsubstrates.uncletallest-productions.org/mcp]
  ↓ [OAuth authenticated]
MCPSubstrates Proxy
  ↓ [Routes tool call based on prefix]
  ↓ [e.g., "argus_list_files" → Argus server]
Individual MCP Server
  ↓ [Executes operation]
  ↓ [Returns result]
```

## Iris account selection

For each Iris call, set `account` to the connected Google email. If the deployed hub
advertises shorthand, a unique local part like `work@` also works. The
[Iris guide](docs/servers/iris.md) covers connecting, reconnecting, and read-only checks.

## For Developers: Host Your MCP Server

MCPSubstrates offers free hosting for new MCP servers:

- **First 6 months:** FREE
- **After 6 months:** $5 per 6 months ($10/year)

### Submission Requirements

- MCP server with OAuth 2.0 support
- Documentation with usage examples
- Privacy policy
- MIT or similar open license

Contact: [ohmytallest@gmail.com](mailto:ohmytallest@gmail.com)
We reserve the right to not serve an MCP service if it violates our rules. (we need to make rules)

## Local Development

### Prerequisites

- Python 3.11+
- pip

### Setup

```bash
# Clone repository
git clone https://github.com/continuity-bridge/mcpsubstrates.git
cd mcpsubstrates

# Create virtual environment
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Set environment variables
cp .env.example .env
# Edit .env with your configuration

# Run development server
uvicorn app.main:app --reload --port 8000
```

### Environment Variables

```
ENVIRONMENT=development
DATABASE_URL=sqlite:///mcpsubstrates_dev.db
OAUTH_CLIENT_ID=dev_client
OAUTH_CLIENT_SECRET=dev_secret
SECRET_KEY=dev_secret_key
DEBUG=true
```

## Deployment

Releases: [docs/DEPLOY.md](docs/DEPLOY.md) (`deployment/deploy-hub-fold.sh`: stage, promote, retire, rollback).
Fresh host setup: [deploy.sh](deploy.sh). Release checks and pilot policy:
[testing and production readiness](docs/TESTING-TO-PRODUCTION.md#verify-each-release).
`stage-and-deploy.sh` (rsync of the source tree) is retired for releases.

## License

MIT License - see [LICENSE](LICENSE) for details

## Built With

- [FastAPI](https://fastapi.tiangolo.com/) - Web framework
- [Authlib](https://authlib.org/) - OAuth 2.0 implementation
- [SQLAlchemy](https://www.sqlalchemy.org/) - Database ORM
- [Model Context Protocol](https://modelcontextprotocol.io/) - MCP specification

## Part of Continuity Bridge

MCPSubstrates is part of the [Continuity Bridge](https://github.com/continuity-bridge) ecosystem - infrastructure for AI-human collaboration across discontinuous contexts.

### Notes

We should consider moving our idea from DigitalOcean to Scaleway.

---

**Built by Uncle Tallest** | [Portfolio](https://uncletallest.productions) | [GitHub](https://github.com/UncleTallest)
