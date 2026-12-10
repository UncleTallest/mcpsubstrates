# GitHub
GitHub exposes repository operations through the `github_*` tools. The hub runs the bundled backend with a per-user `GITHUB_TOKEN`.
## Connect and verify
1. Set `GITHUB_TOKEN` in the GitHub dashboard card, using a token with access to the intended test repository. [Dashboard](https://mcpsubstrates.uncletallest-productions.org/dashboard)
2. Call `github_list_my_repos` or fetch a known test repository. Confirm a repository granted to the test token is visible.
3. If a repository is missing, verify that the token is current and sees that repository. Check any organization approval or repository-selection requirements that apply to your token.
## Release checks
Test reads first with a narrowly scoped token. In a disposable repository, verify only the write operations you intend to expose to testers. Confirm a second test user cannot use the first user's credentials or read a repository absent from their own token grants. [Server configuration](../../servers.json) · [Testing and production readiness](../TESTING-TO-PRODUCTION.md)
