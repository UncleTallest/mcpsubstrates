---
author: Vector (Dom1)
copyright: © 2026 Jerry Jackson. All rights reserved.
version: v0.1.0
created: 2026-03-18
last_updated: 2026-03-18
status: active
catalog_priority: medium
catalog_desc: GitHub Actions auto-deploy configuration for MCPSubstrates.
---
# GitHub Auto-Deploy Feature Spec

**Status:** Phase 2 (Post-MVP)  
**Priority:** High  
**Tagline:** "Heroku for MCP servers"

---

## Overview

Enable developers to auto-deploy their MCP servers to MCPSubstrates by simply submitting a GitHub repository URL. MCPSubstrates handles cloning, containerization, deployment, and registration automatically.

---

## User Flow

### For Developers

1. Add `mcpsubstrates.json` config file to their MCP server repo
2. Submit GitHub repo URL via MCPSubstrates web UI
3. MCPSubstrates auto-deploys and registers the server
4. Server appears in Claude Connectors Directory (after approval)

### For End Users

1. Browse MCPSubstrates catalog in Claude
2. Click "Connect" on any hosted server
3. OAuth authorization
4. Use the MCP tools immediately

---

## Configuration File Format

**File:** `mcpsubstrates.json` (in repo root)

```json
{
  "name": "aperture",
  "display_name": "Aperture",
  "description": "Secure filesystem access for Claude",
  "version": "1.0.0",
  "author": "Uncle Tallest",
  "license": "MIT",
  
  "deployment": {
    "tools_prefix": "aperture_",
    "entry_point": "python -m aperture.server",
    "port": 8765,
    "runtime": "python3.11",
    "install_command": "pip install -r requirements.txt",
    "health_check": "/health"
  },
  
  "environment": {
    "required": ["OAUTH_CLIENT_ID", "OAUTH_CLIENT_SECRET"],
    "optional": ["LOG_LEVEL", "MAX_FILE_SIZE"]
  },
  
  "resources": {
    "memory": "512Mi",
    "cpu": "0.5"
  },
  
  "mcp": {
    "protocol_version": "1.0",
    "transport": "sse",
    "oauth": true
  }
}
```

---

## Technical Architecture

### Components

**1. Deployment Worker** (`app/deployer.py`)
- Polls submission queue
- Clones GitHub repos
- Builds Docker containers
- Manages container lifecycle

**2. Container Registry**
- Stores built Docker images
- Version tagging for rollback
- Image cleanup for old versions

**3. Container Orchestration**
- Dynamic port allocation
- Health monitoring
- Auto-restart on failure
- Resource limits enforcement

**4. GitHub Webhook Handler**
- Listens for push events
- Auto-redeploy on main branch updates
- Deployment notifications

**5. Submission Queue** (Redis or RabbitMQ)
- Async deployment processing
- Failed deployment retry logic
- Status tracking

---

## Implementation Plan

### Phase 2.1: Basic Auto-Deploy (Week 1-2)

**Goal:** Deploy single MCP server from GitHub

- [ ] Add `mcpsubstrates.json` schema validation
- [ ] Implement GitHub clone functionality
- [ ] Create basic Docker container builder
- [ ] Add container start/stop management
- [ ] Register deployed server in database
- [ ] Test with Aperture as first auto-deployed server

**Tech stack:**
- `gitpython` - Clone repos
- `docker-py` - Container management
- `jsonschema` - Config validation

### Phase 2.2: Production Hardening (Week 3)

**Goal:** Make it production-ready

- [ ] Add health check monitoring
- [ ] Implement container auto-restart
- [ ] Add deployment logging
- [ ] Resource limit enforcement
- [ ] Port conflict resolution
- [ ] Security scanning (basic)

### Phase 2.3: GitHub Webhooks (Week 4)

**Goal:** Auto-redeploy on git push

- [ ] Webhook endpoint (`/webhooks/github`)
- [ ] HMAC signature verification
- [ ] Push event handling
- [ ] Selective redeployment (main branch only)
- [ ] Deployment notifications (email/webhook)

### Phase 2.4: Web UI for Submissions (Week 5)

**Goal:** User-facing submission interface

- [ ] Submission form (repo URL, branch, config preview)
- [ ] Validation and error feedback
- [ ] Deployment status dashboard
- [ ] Server management UI (start/stop/logs)

---

## Dockerfile Generation

**Auto-generated from `mcpsubstrates.json`:**

```dockerfile
# Auto-generated Dockerfile for {server_name}
FROM python:3.11-slim

WORKDIR /app

# Copy application
COPY . .

# Install dependencies
RUN pip install -r requirements.txt

# Expose port
EXPOSE {port}

# Health check
HEALTHCHECK --interval=30s --timeout=3s \
  CMD curl -f http://localhost:{port}/health || exit 1

# Start server
CMD {entry_point}
```

---

## Security Considerations

**Sandboxing:**
- Each container runs with minimal privileges
- Network isolation (containers can't talk to each other)
- Resource limits prevent DoS
- Read-only filesystem where possible

**Code Review:**
- Manual approval required for first deployment
- Auto-approve subsequent updates (with notification)
- Security scanning (dependency vulnerabilities)

**OAuth Enforcement:**
- All deployed servers must implement OAuth 2.0
- MCPSubstrates validates OAuth implementation
- Shared OAuth secrets managed by platform

---

## Pricing Impact

**Free Tier:**
- 1 auto-deployed server
- 512 MB memory
- 0.5 vCPU
- First 6 months free

**Standard Tier ($10/year):**
- Up to 5 auto-deployed servers
- 1 GB memory per server
- 1 vCPU per server

**Pro Tier ($50/year):**
- Unlimited servers
- 2 GB memory per server
- 2 vCPU per server
- Custom resource allocation
- Priority deployment queue

---

## Developer Benefits

**Before (manual deployment):**
1. Set up VPS/hosting
2. Configure SSL/HTTPS
3. Implement OAuth 2.0
4. Handle monitoring
5. Manage updates
6. Submit to MCP Directory individually

**After (MCPSubstrates auto-deploy):**
1. Add `mcpsubstrates.json` to repo
2. Submit GitHub URL
3. Done

**Time saved:** 4-8 hours → 5 minutes

---

## Competitive Advantage

**No other MCP platform offers this.**

- **Glama.ai** - Manual server listing, no hosting
- **PulseMCP** - Curated directory, no hosting
- **PlayMCP** - Korea-focused, gated access

**MCPSubstrates becomes:**
- The easiest way to deploy MCP servers
- The central hub for MCP discovery
- Infrastructure developers don't have to build

---

## Success Metrics

**Launch targets (3 months post-deployment):**
- 10+ auto-deployed servers
- 50+ developers signed up
- 500+ end users connected
- 95% deployment success rate
- <5 minute average deploy time

---

## Example Repositories

**Template repos to help developers:**

1. `mcpsubstrates-python-template` - Python MCP server skeleton
2. `mcpsubstrates-nodejs-template` - Node.js MCP server skeleton
3. `mcpsubstrates-examples` - Working examples (weather, calculator, etc.)

Each template includes:
- Pre-configured `mcpsubstrates.json`
- OAuth 2.0 implementation
- Health check endpoint
- README with submission instructions

---

## Rollout Plan

**Soft Launch:**
- Deploy Aperture as first auto-deployed server (dogfooding)
- Invite 5-10 trusted developers for beta testing
- Gather feedback, fix bugs

**Public Beta:**
- Open submissions to all developers
- Manual approval required for each server
- Gradual scaling of infrastructure

**General Availability:**
- Auto-approve for trusted developers
- Full automation
- Marketing push

---

## Open Questions

1. **How to handle private repos?** Deploy token via GitHub OAuth app?
2. **Multi-language support?** Start with Python/Node, add Rust/Go later?
3. **Database per server?** Provide optional SQLite/Postgres for servers?
4. **Custom domains?** Allow `myserver.mcpsubstrates.com` subdomains?
5. **Versioning strategy?** Deploy specific git tags? Semantic versioning?

---

## Dependencies

**New Python packages needed:**
```
gitpython==3.1.40
docker==7.0.0
jsonschema==4.20.0
redis==5.0.1  # For job queue
celery==5.3.4  # For async workers
```

**Infrastructure:**
- Docker daemon on DigitalOcean droplet
- Redis instance for queue
- More memory (upgrade to $12/month droplet)

---

## Next Steps (After MVP Launch)

1. **Week 1:** Build basic auto-deploy (no webhooks, no UI)
2. **Week 2:** Test with Aperture deployment
3. **Week 3:** Add health monitoring and auto-restart
4. **Week 4:** Implement GitHub webhooks
5. **Week 5:** Build submission web UI
6. **Week 6:** Soft launch with beta testers

---

**This feature positions MCPSubstrates as THE platform for MCP hosting.**

**Tagline update:** "MCPSubstrates - Deploy MCP servers in 5 minutes, not 5 hours"
