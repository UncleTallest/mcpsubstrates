# Forgejo
Forgejo exposes repository operations through the `forgejo_*` tools. The hub runs the bundled Forgejo backend using each user's configured instance URL and access token.
## Connect and verify
1. In the Forgejo dashboard card, set `GITEA_URL` and `GITEA_TOKEN`. The instance must be reachable from the hub. [Dashboard](https://mcpsubstrates.uncletallest-productions.org/dashboard)
2. Call `forgejo_list_repos` or fetch a known repository with `forgejo_get_repo`. Confirm the response is from the expected instance and accessible to that token.
3. If listing fails, check the configured instance URL, then check token validity and repository access from that instance.
## Release checks
Use a disposable repository for write tests. Before adding testers, verify the hub only permits intended outbound destinations for user-configured Forgejo URLs. Confirm one test user's credentials yield only that user's repository access. [Server configuration](../../servers.json) · [Testing and production readiness](../TESTING-TO-PRODUCTION.md)
