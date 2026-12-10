# Obsidian
Obsidian exposes vault access through the `obsidian_*` tools and the Obsidian Local REST API. The hub uses each user's vault endpoint and API key.
## Connect and verify
1. In the Obsidian dashboard card, set `OBSIDIAN_REST_URL` to your approved vault endpoint and set `OBSIDIAN_API_KEY`. The endpoint must be reachable from the hub. A loopback address points to the hub's own network environment. [Dashboard](https://mcpsubstrates.uncletallest-productions.org/dashboard)
2. Call `obsidian_list_vault_files` against a disposable test vault and verify you can see a known test note.
3. If the call fails, check that the Local REST API is running and reachable from the hub, then check the key and the endpoint's TLS configuration.
## Release checks
Verify outbound destination restrictions before enabling new user-supplied vault endpoints. Use a scratch note for write checks and confirm separate users receive only the vault access authorized by their own keys. [Server configuration](../../servers.json) · [Testing and production readiness](../TESTING-TO-PRODUCTION.md)
