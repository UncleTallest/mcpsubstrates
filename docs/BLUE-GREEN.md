# Blue-green deployment

> **Superseded 2026-12-10 for releases.** The hub is now one container per release, switched by a Caddy reload:
> see [DEPLOY.md](DEPLOY.md). The compose slots, `switch-color.sh` and the blue/green OAuth routing below describe
> the pre-fold layout and are kept for history and for the snapshot rehearsal idea.

## Rehearse a private candidate
The rehearsal starts an image alongside the running hub in a separate Compose project and network. It publishes no host port. Caddy continues to use the running production service. The candidate runs database startup against a checked SQLite snapshot in a private host directory. It reads the existing application environment for OAuth and token encryption configuration.
Build and tag a candidate image, then run this on the deployment host. The launcher checks the candidate's native SQLite binding and discovers the actual data mount from the running container before taking a consistent backup.
```bash
sudo bash deployment/start-green-check.sh mcpsubstrates-candidate:RELEASE
```
Save the printed state directory and wait for startup. Use an operator test token valid in the snapshot and an explicitly selected Google account with a known fixture. Store the token in a private file and pass it on stdin. The check connects inside the candidate container and runs authenticated MCP discovery and a read-only Iris listing.
```bash
sudo docker compose --env-file "$STATE/compose.env" \
  -f deployment/compose.green-check.yml exec -T green python3 -B -c \
  "$(cat deployment/smoke-green.py)" \
  --account "$GOOGLE_ACCOUNT" --folder-id "$TEST_FOLDER_ID" \
  --expected-child-id "$TEST_ITEM_ID" < "$PRIVATE_HUB_TOKEN_FILE"
```
Use `down` with the same Compose and environment files to stop the rehearsal. The private state directory remains available for diagnosis. It contains a production database copy, so retain or retire it under the token database backup policy.
## Rehearse the switch
Use the same image as blue for the first cutover rehearsal. Green's production Compose file uses the existing Caddy network and the exact existing named database volume. The private rehearsal project uses a copy. Stop the private project before starting a live green slot on a host with limited memory. Configure `MCP_GREEN_IMAGE`, `MCP_GREEN_APP_ENV`, `MCP_LIVE_VOLUME`, and `MCP_LIVE_NETWORK` from the running host. Review image compatibility before attaching another release to the authoritative database.
First run `switch-color.sh arm-blue` in a low-traffic window. This applies the drain setting while keeping the upstream on blue. The bootstrap config has no drain delay, so active connections need particular care during this one-time reload. With the live green slot up, run `switch-color.sh green GOOGLE_ACCOUNT FOLDER_ID EXPECTED_CHILD_ID` with the authorized hub bearer supplied privately on stdin. The script checks the shared database mount, authenticated Iris, and Caddy-to-upstream reachability before applying the validated configuration. Run `switch-color.sh blue` to reverse the route. Verify the served color and repeat the account and large-response checks after the switch and reversal.
The first routing layout keeps Google consent and hub authorization endpoints on blue. Keep blue healthy and available during this period. Moving authorization to green and retiring blue requires migrating pending state or draining the original flows first.

## Preserve the public tool policy during rollback
When introducing or updating an access policy, build the rollback application image with the previous Iris bundle and the same hub policy as green. Deploy it with `deployment/compose.blue-live.yml` and set `MCP_BLUE_APP_UPSTREAM=mcpsubstrates-blue-policy` consistently for `arm-blue`, `green`, and `blue`. Keep the original `mcpsubstrates` container serving OAuth routes. Both application slots must mount the same authoritative data volume as that container.

Set `MCP_TRUSTED_PILOT_EMAILS` to the existing private testers in both application slots. Ordinary authenticated users can discover and use Iris and GitHub. Check the dashboard, both MCP transports, token and enable routes, and a direct call to a known private tool with an ordinary member before exposing enrollment.

## Google feature consent routing

The scope-enabled release stores short-lived, single-use OAuth state in the
authoritative database. New Google start requests and callbacks with an
`iris2-` state go to the scope-enabled service. Keep callbacks with an older
state on the original authorization service until legacy requests expire.
The hub's login, registration, token and revocation routes remain on the
original authorization service.

During an application rollback, leave the scope-enabled service available for
Google start and callback routes. This preserves incremental grants for users
who reconnect and allows in-flight requests to finish while the prior
application serves traffic. Both application versions use the same token table.
Scope metadata is stored separately and is invalidated if an older version
replaces the encrypted token. Validate the scope route and ordinary member tool
access on both sides of the switch. [Caddy template](../deployment/Caddyfile.scopes)

## Before switching traffic
- Treat each MCPSubstrates image and its bundled Iris revision as one release. Keep tool changes additive while both versions can serve clients. Record color, hub revision, Iris revision, selected test account, and fixture identity for each observation.
- Keep one authoritative production database. The rehearsal snapshot is disposable and will miss later live writes. Plan compatible schemas for both versions, including encrypted tokens, account labels, and scope metadata. Apply migrations once, and exercise rollback with existing stored grants. [SQLite backup](https://sqlite.org/backup.html) · [SQLite concurrency](https://sqlite.org/wal.html#concurrency)
- Keep an OAuth flow on its original color, or move pending authorization state to shared storage before both colors serve callbacks. The current nonce store is in process memory. Rehearse active MCP connection handling separately. [Google OAuth handler](../app/google_oauth.py) · [Caddy streaming behavior](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy#streaming)
- Add and rehearse the Caddy switch and reversal only after the candidate passes the authenticated gate. Verify rollback with existing accounts and the large-response fixture, since returning to an older frame limit can restore the ZIP failure. [Caddy reload](https://caddyserver.com/docs/command-line#caddy-reload)
