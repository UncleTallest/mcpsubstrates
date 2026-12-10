# Testing and production readiness
## Five-person Iris pilot
On 2026-12-08 the operator reported two hub users and seven connected Google accounts. The proposed expansion is up to five more people. Track hub users and Google test accounts separately, since one person can connect multiple Google identities.
1. The public catalog contains Iris and GitHub. The hub applies the same audience check to dashboard visibility, enablement, credential management, and both MCP transports. Keep the private tester list in `MCP_TRUSTED_PILOT_EMAILS` and verify the policy in both deployment colors before accepting public enrollments.
2. Keep Forgejo private until a test user can connect to their own public Forgejo instance without tailnet access and the hub can prove that the same user cannot reach the operator’s instance or other private destinations. Test redirects and DNS/address changes as part of the destination check. Verify the Obsidian endpoint boundary separately. [Forgejo guide](servers/forgejo.md) · [Obsidian guide](servers/obsidian.md)
3. Ask each tester privately for the email they will use to sign in to MCPSubstrates and the Google account they will connect to Iris. Approve the hub access request through the dashboard. Add the intended Google identity to the OAuth test-user list separately. Keep the pilot to one Google account per tester initially unless a test needs a second account. [Dashboard](https://mcpsubstrates.uncletallest-productions.org/dashboard)
4. Tell testers to use a disposable Drive folder and Sheet. Start with a read-only listing from an explicitly selected Google account. Give them the Iris guide and the current regression vectors, and collect the client, timestamp, tool, expected result, and exact error or observed result. Ask for redacted details. [Iris guide](servers/iris.md)
5. Set expectations that the Google consent screen may show a testing or verification notice. External Testing allows up to 100 listed Google accounts. Because Iris requests Drive access, Google testing authorizations expire after seven days, so reauthorization is expected during a longer pilot. [Google OAuth audience settings](https://support.google.com/cloud/answer/15549945?hl=en)
## Verify each release

Release with the [deploy runbook](DEPLOY.md): stage beside the live hub, promote, retire, roll back if needed. See [remaining work](REMAINING-WORK.md) for the next release and pilot checks.
- A release that changes Iris needs a full image build: the routine process only replaces `app/`. Build the intended Iris revision first; the hub image copies prebuilt Iris output and Node dependencies. Confirm the artifacts match the intended release, including the native dependency built for the target runtime. [Dockerfile](../Dockerfile)
- Before any token schema migration, take a consistent backup of the live SQLite volume and retain the previous image. Preserve the effective token encryption key. Dry-run the migration against a copy and verify existing connected accounts afterward. [Compose volumes](../docker-compose.yml) · [Token storage](../app/database.py)
- Check authenticated discovery and run the read-only checks in the individual server guides using appropriate test accounts. Test both authorized and unauthorized access for restricted servers. Record hub and backend revisions and the result of each check. Update the Iris release and regression report shared with the testing cohort after each deployment.
### Refresh the tool counts

Update the [tool inventory](servers/TOOL-COUNTS.md) after public cutover and whenever a running backend changes its discovered tools. Use the operator-authorized `GET /servers` response from the active hub so the snapshot includes restricted servers. Read the deployment color (now `hub-<commit>`) and `tools_discovered` from the same hub's `GET /health`. Feed the discovery response through stdin. Keep the bearer token and the discovery response out of the repository.

```bash
python3 docs/servers/update-tool-counts.py \
  --color "$DEPLOYMENT_COLOR" --expected-total "$TOOLS_DISCOVERED" \
  --date "$(date -I)" < "$OPERATOR_DISCOVERY_JSON"
```

The updater leaves the chart untouched when the counts match. A mismatch between operator discovery and health, or a change to the server list, requires a fresh discovery check before recording counts.

## Before public production
Plan the production Google OAuth project and client separately from the test project. Inventory what Iris requests, prepare the verified domains and privacy disclosures, and complete the required Google verification for the scopes in use. Full Drive access is a restricted scope. Confirm how existing testers will reconnect if the production OAuth client is different. [Google production readiness](https://developers.google.com/identity/protocols/oauth2/production-readiness/policy-compliance) · [Drive scope classification](https://developers.google.com/workspace/drive/api/guides/api-specific-auth)
