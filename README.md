---
author: Vector (Dom1)
copyright: © 2026 Jerry Jackson. All rights reserved.
version: v0.2.0
created: 2026-03-18
last_updated: 2026-07-10
status: active
catalog_priority: medium
catalog_desc: MCPSubstrates README. Production-ready MCP hosting platform with OAuth. Fronts Argus and future integrations at mcp.uncletallest.productions.
---
# MCPSubstrates

**MCP servers across substrates**

MCPSubstrates is a production-ready hosting platform for Model Context Protocol (MCP) servers. Built by [UncleTallest](https://github.com/UncleTallest), it provides secure OAuth-based access to tools like Argus (filesystem access) and future integrations for Claude and other AI assistants.

## Platform URL

**Production:** `https://mcp.uncletallest.productions`

## Hosted Servers

- **Argus** - Secure filesystem access for Claude

## Features

- OAuth 2.0 authentication
- SSE (Server-Sent Events) transport
- Multi-server proxy architecture
- Per-user server enablement
- Production HTTPS hosting

## Architecture

MCPSubstrates acts as a proxy server that routes tool calls to appropriate MCP servers based on tool naming conventions. Users authenticate once via OAuth and can enable/disable specific servers.

```
Claude.ai
  ↓ [Custom connector: https://mcp.uncletallest.productions/sse]
  ↓ [OAuth authenticated]
MCPSubstrates Proxy
  ↓ [Routes tool call based on prefix]
  ↓ [e.g., "argus_list_files" → Argus server]
Individual MCP Server
  ↓ [Executes operation]
  ↓ [Returns result]
```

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

See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for production deployment instructions.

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
