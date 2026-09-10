---
author: Vector (Dom1)
copyright: © 2026 Jerry Jackson. All rights reserved.
version: v0.1.0
created: 2026-03-18
last_updated: 2026-03-18
status: active
catalog_priority: medium
catalog_desc: MCPSubstrates development roadmap. Planned features and server registrations.
---
# MCPSubstrates Roadmap

**Last Updated:** 2026-03-22  
**Status:** Pre-MVP  

---

## Vision

**MCPSubstrates** is the easiest way to deploy and discover MCP servers. Developers push code to GitHub, and MCPSubstrates handles deployment, OAuth, SSL, and MCP Directory submission automatically.

**Tagline:** "Deploy MCP servers in 5 minutes, not 5 hours"

---

## Phase 1: MVP (Weeks 1-4)

**Goal:** Launch basic hosting platform with manual deployment

### Week 1: Core Infrastructure ✅ COMPLETE
- [x] FastAPI app structure
- [x] SQLAlchemy models (User, MCPServer, UserServer, OAuthToken)
- [x] OAuth 2.0 flow (authorize + token endpoints)
- [x] SSE proxy endpoint for tool routing
- [x] Server registry with tool prefix routing
- [x] GitHub repo created and pushed
- [x] Basic documentation (architecture, deployment)

### Week 2: Aperture Integration
- [ ] Port existing Aperture OAuth implementation
- [ ] Register Aperture as first hosted server
- [ ] Test end-to-end flow (OAuth → tool call → response)
- [ ] Local testing with ngrok/Serveo tunnel

### Week 3: DigitalOcean Deployment
- [ ] Register uncletallest.productions domain (Porkbun $12)
- [ ] Set up Cloudflare DNS + email routing
- [ ] Create DigitalOcean App Platform app ($5/month)
- [ ] Configure environment variables (OAuth secrets)
- [ ] Deploy to `mcp.uncletallest.productions`
- [ ] SSL certificate verification

### Week 4: MCP Directory Submission
- [ ] Finalize privacy policy
- [ ] Write comprehensive API documentation
- [ ] Create developer onboarding guide
- [ ] Submit Aperture to Anthropic's MCP Directory
- [ ] Announce on Claude Discord / Twitter

**Success Criteria:**
- ✅ Aperture accessible via `mcp.uncletallest.productions/sse`
- ✅ OAuth flow works end-to-end
- ✅ Users can connect via Claude Connectors Directory
- ✅ Platform handles 10+ concurrent users

---

## Phase 2: GitHub Auto-Deploy (Weeks 5-10)

**Goal:** Enable one-click deployment from GitHub repos

### Week 5-6: Core Auto-Deploy
- [ ] Design `mcpsubstrates.json` schema
- [ ] Implement GitHub repo cloning (`gitpython`)
- [ ] Build Docker container generator
- [ ] Container orchestration (start/stop/health checks)
- [ ] Port allocation and conflict resolution
- [ ] Deploy first auto-deployed server (test with Aperture migration)

**Deliverables:**
- `app/deployer.py` - Deployment worker
- `app/containers.py` - Docker management
- Dockerfile generation from config
- SQLite schema updates (add `deployment_type` field)

### Week 7-8: Production Hardening
- [ ] Health check monitoring (30s intervals)
- [ ] Auto-restart on failure
- [ ] Resource limits enforcement (memory/CPU caps)
- [ ] Deployment logging and error tracking
- [ ] Security scanning (dependency vulnerabilities)
- [ ] Rollback mechanism (keep previous 3 versions)

### Week 9: GitHub Webhooks
- [ ] Webhook endpoint (`/webhooks/github`)
- [ ] HMAC signature verification
- [ ] Push event handling (main branch only)
- [ ] Selective redeployment logic
- [ ] Deployment notifications (email/webhook to developer)

### Week 10: Submission UI
- [ ] Web dashboard for developers
- [ ] Repo submission form (URL + branch)
- [ ] Config validation and preview
- [ ] Deployment status tracking
- [ ] Server management (start/stop/logs/metrics)

**Success Criteria:**
- ✅ Developer submits GitHub URL → server deploys in <5 minutes
- ✅ Push to main branch → auto-redeploy
- ✅ 95%+ deployment success rate
- ✅ 5+ external developers using platform

---

## Phase 3: Growth & Scale (Months 3-6)

**Goal:** Become the default MCP hosting platform

### Month 3: Developer Experience
- [ ] Template repositories (Python, Node.js, Rust starters)
- [ ] CLI tool for local testing (`mcpsubstrates dev`)
- [ ] Documentation site (docs.uncletallest.productions)
- [ ] Video tutorials and walkthroughs
- [ ] Developer Discord community

### Month 4: Platform Features
- [ ] Custom subdomain support (`myserver.mcpsubstrates.com`)
- [ ] Environment variable management UI
- [ ] Database provisioning (optional SQLite/Postgres per server)
- [ ] Usage analytics dashboard
- [ ] Rate limiting and quotas

### Month 5: Enterprise Features
- [ ] Multi-language support (Rust, Go, Ruby)
- [ ] Private server deployments (OAuth-gated discovery)
- [ ] Team accounts (shared server management)
- [ ] SLA guarantees (99.9% uptime)
- [ ] Priority support queue

### Month 6: Monetization Launch
- [ ] Billing integration (Stripe)
- [ ] Pricing tiers (Free/Standard/Pro)
- [ ] Usage-based pricing for compute overages
- [ ] Affiliate program for referrals

**Revenue Model:**
- **Free Tier:** 1 server, 512MB RAM, 0.5 vCPU, first 6 months free
- **Standard ($10/year):** 5 servers, 1GB RAM, 1 vCPU per server
- **Pro ($50/year):** Unlimited servers, 2GB RAM, 2 vCPU, custom resources

**Target Metrics (Month 6):**
- 50+ auto-deployed servers
- 200+ developers signed up
- 1,000+ end users connected
- $500/month recurring revenue (50 paid servers)

---

## Phase 4: Ecosystem (Months 7-12)

**Goal:** Build the MCP ecosystem hub

### Server Marketplace
- [ ] Public server directory with ratings/reviews
- [ ] Featured servers and collections
- [ ] Server certification program (security audits)
- [ ] Monetization for server developers (paid tiers)

### Integration Platform
- [ ] Pre-built integrations library (Gmail, Slack, GitHub, etc.)
- [ ] Visual workflow builder (connect servers together)
- [ ] Zapier-style automation triggers
- [ ] API access for third-party platforms

### Community & Content
- [ ] Monthly MCP developer newsletter
- [ ] Case studies and success stories
- [ ] MCP conference / meetup sponsorship
- [ ] Open-source contributor recognition program

---

## Technical Debt & Infrastructure

### Ongoing Improvements
- [ ] Migrate from SQLite to PostgreSQL (>100 servers)
- [ ] Implement Redis caching layer
- [ ] Add CDN for static assets
- [ ] Set up monitoring (Prometheus + Grafana)
- [ ] Implement comprehensive test suite (>80% coverage)
- [ ] Security audits (quarterly penetration testing)

### Scaling Checkpoints
- **10 servers:** Current architecture (DigitalOcean $5/month droplet)
- **50 servers:** Upgrade to $12/month droplet + PostgreSQL
- [ ] **100 servers:** Multi-droplet deployment + load balancer
- [ ] **500 servers:** Kubernetes cluster migration
- [ ] **1,000+ servers:** Multi-region deployment

---

## Open Questions & Decisions Needed

1. **Private repos:** GitHub OAuth app or deploy tokens?
2. **Multi-language support:** Start with Python/Node only, or immediate multi-lang?
3. **Database per server:** Provide optional managed SQLite/Postgres?
4. **Custom domains:** Allow full custom domains or just subdomains?
5. **Versioning:** Deploy from git tags? Semantic versioning enforcement?
6. **Server discovery:** Public by default or opt-in to directory?

---

## Competitive Landscape

**Current MCP Platforms:**
- **Glama.ai** - Manual server listing, no hosting, discovery-focused
- **PulseMCP** - Curated directory, no hosting, search-focused
- **PlayMCP (Kakao)** - Korea-focused, gated account creation, hosting unclear

**MCPSubstrates Differentiators:**
- ✅ **One-click GitHub deployment** (no other platform offers this)
- ✅ **Managed OAuth** (platform handles all auth complexity)
- ✅ **Automatic MCP Directory submission** (developers don't deal with Anthropic)
- ✅ **Developer-first pricing** (free for 6 months, $10/year after)

**Market Opportunity:**
- MCP is brand new (launched Dec 2024)
- No dominant hosting platform yet
- Developers need easier deployment
- Anthropic promoting MCP heavily

---

## Success Metrics

**Phase 1 (MVP):**
- ✅ Aperture live on platform
- ✅ 10+ end users connected
- ✅ MCP Directory approval

**Phase 2 (Auto-Deploy):**
- ✅ 5+ external developers using platform
- ✅ 10+ auto-deployed servers
- ✅ 95%+ deployment success rate

**Phase 3 (Growth):**
- 50+ servers
- 200+ developers
- 1,000+ end users
- $500/month revenue

**Phase 4 (Ecosystem):**
- 200+ servers
- 1,000+ developers
- 10,000+ end users
- $5,000/month revenue

---

## Next Immediate Actions

**This Weekend (2026-03-22/23):**
1. Test MCPSubstrates locally (`python -m app.main`)
2. Fix any startup errors
3. Integrate Aperture OAuth code
4. Test end-to-end flow with ngrok tunnel

**Next Week (2026-03-24-28):**
1. Register uncletallest.productions domain
2. Set up Cloudflare DNS
3. Deploy to DigitalOcean App Platform
4. Submit Aperture to MCP Directory

**Following Week (2026-03-31-04-04):**
1. Start GitHub Auto-Deploy implementation
2. Design `mcpsubstrates.json` schema
3. Build Docker container generator
4. Test with Aperture migration

---

**This roadmap is a living document. Update as priorities shift and learnings emerge.**

**Most important principle: Ship early, iterate fast, listen to developers.**
