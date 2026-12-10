---
author: Scriptor (Dom1)
copyright: © 2026 Jerry Jackson. All rights reserved.
version: v1.0.1
created: 2026-12-10
last_updated: 2026-12-10
updated_by: Uncle Tallest (Jerry)
status: active
catalog_priority: high
catalog_desc: How to release the MCPSubstrates hub - stage, promote, retire, rollback with deployment/deploy-hub-fold.sh.
---
# Deploying MCPSubstrates

This is the release process since 2026-12-09, when the side containers were folded into one hub. It replaces the
compose-based steps in [BLUE-GREEN.md](BLUE-GREEN.md) and the `stage-and-deploy.sh` rsync flow for routine releases.
[deploy.sh](../deploy.sh) is still the way to set up a **fresh host**; nothing else in it applies to releases.

## What runs on the host

GCP e2-micro (about 1 GB RAM), Docker:

| Container | Role |
|---|---|
| `caddy` | TLS, the public site (static files from its data volume), and routing to the hub |
| `mcpsubstrates-hub-<commit>` | The hub: MCP, OAuth, dashboard, Google consent, Iris Picker. One per release |

- Network `mcpsubstrates_web`; data volume `mcpsubstrates_mcpsubstrates-data:/data` (SQLite, token store).
- Caddy routes `/` with `Accept: text/html`, `/privacy` and the site assets to static files; everything else goes to
  the hub, with the response header `X-MCPSubstrates-Color: hub-<commit>` so you can see which release answered.
- Each release gets its **own container name**, so the switch is a Caddy reload with no downtime. The previous
  release is stopped, never removed, and is the rollback target.

## Rules

1. **Commit before you deploy.** The release is a commit id. The script refuses anything that isn't one, and builds
   only from `git archive <commit> app`. Nothing reaches the host that isn't in git.
2. Run the local tests on that commit first (see below).
3. The script only replaces `app/` on top of the live image. It stops if any `app/*.py` differs from the live hub
   other than the files you said you'd change (`EXPECTED_CHANGES`). That catches live-only code that git doesn't
   have: add it to the branch, then stage again.
4. Don't promote while a Google consent is in progress; the script checks and tells you to wait (10 minutes max).
5. Secrets never leave the host. The hub's environment is copied from the running container into a root-only file
   in the stage directory.

### Iris changes

Iris's compiled code (`dist/`) can ride along: put `iris.tar` in the stage directory and set `EXPECTED_IRIS_CHANGES`
to the `dist/` JavaScript files the release changes (relative to `dist/`, space-separated). Stage compares every Iris
`.js` file with the live container and **stops if anything else differs**. That is the guard against an Iris repo
that is behind what's live (it was, on 2026-12-10). It also loads Iris in the new container and prints its tool list.

```bash
cd ~/Datasets/Substrate/tools/external-tools/MCP-servers/iris
git status                                   # clean, committed, pushed
npm run build                                # tsc -> dist/
for t in test-calendar-photos.js test-calendar-edit.js test-drive-docs.js test-drive-list.js; do node --test $t; done
tar -cf /tmp/iris.tar dist
```

Then copy `/tmp/iris.tar` to the host with the other files and stage with, for example,
`EXPECTED_CHANGES="registry.py" EXPECTED_IRIS_CHANGES="tools/calendar-tools.js"`.

### What this process does *not* cover

- New Iris dependencies (`node_modules`), the `Dockerfile`, `requirements.txt`, or anything outside `app/` and Iris's
  `dist/`. The overlay reuses the live image's dependencies. A release that changes those needs a full image build;
  it isn't scripted yet. Plan it as its own release.
- Database schema migrations. Back up the volume first (see [TESTING-TO-PRODUCTION.md](TESTING-TO-PRODUCTION.md)).

## 1. Prepare (on your machine)

```bash
cd ~/Datasets/Substrate/tools/external-tools/MCP-servers/mcpsubstrates
git status                      # clean
git push                        # the commit is on GitHub
c=$(git rev-parse --short HEAD)
echo $c                         # save this value for use on the host side

# local tests (from the repo root, against a throwaway database; all must pass)
export DATABASE_URL=sqlite:////tmp/mcps-test.db
python3 -B -m unittest test_account_and_stdio test_google_grants test_public_tool_policy
python3 -B -m unittest test_calendar_write_gate test_prepared_sets test_opt_in test_rollout test_shared_files
for t in test_mcp_auth test_dashboard_routes test_login_pages; do python3 -B $t.py || break; done   # print *-OK

# release files
git archive "$c" app -o /tmp/app-$c.tar
git show "$c":deployment/deploy-hub-fold.sh > /tmp/deploy-hub-fold.sh

# the public site, from the site repo's newest tag
site=~/Datasets/Cubicles/Museum/Fabrica/uncletallest-productions/mcpsubstrates-site
git -C $site fetch --tags
tag=$(git -C $site describe --tags --abbrev=0 origin/main); echo "site tag: $tag"
git -C $site archive "$tag" -o /tmp/site.tar
```

Operator checks that run inside a hub container (read-only) live in `deployment/checks/`:
`check_fixture.py` (which fixture items a limited account can open) and `check_migrated.py` (a switched account's
grants and Picker token). Both read their account from environment variables; see each file's header.

`site.tar` is the public site (`index.html`, `privacy.html`, `assets/`), built from the newest tag of MoAS's
`mcpsubstrates-site` repo (MoAS tags each site change, e.g. `v2026.12.1`). Untagged commits on its `main` are not
shipped. Only the files Caddy routes are served: `/`, `/privacy`, `/favicon.ico` and the five `assets/` files listed
in `deploy-hub-fold.sh`. A new asset file needs that list changed too.

**Site-only update** (no hub release; Caddy serves the files straight from disk, no reload). On the host, as root,
with the new `site.tar` in `/tmp`:

```bash
live=$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/etc/caddy/Caddyfile"}}{{.Source}}{{end}}{{end}}' caddy)
D=$(grep -m1 -oP 'root \* \K\S+' "$live"); echo "$D"
docker exec caddy sh -c "rm -rf $D.next && mkdir -p $D.next"
docker exec -i caddy tar -xf - -C "$D.next" < /tmp/site.tar
docker exec caddy sh -c "rm -rf $D.prev; mv $D $D.prev; mv $D.next $D"
```

The previous site stays in `site.prev` for a rollback.

## 2. Stage (on the host, as root)

```bash
scp /tmp/app-$c.tar /tmp/deploy-hub-fold.sh /tmp/site.tar $HOST:/tmp/      # HOST: e.g. mcpsubstrates-gcp
ssh $HOST
sudo -i
c=<value of $c you used earlier during the prepare stage>
S=$(mktemp -d /var/tmp/hub-rel.XXXXXX)          # a fresh dir every release: stage reuses a base_container file it finds
mv /tmp/app-$c.tar $S/app.tar; mv /tmp/site.tar $S/; install -m 700 /tmp/deploy-hub-fold.sh $S/
EXPECTED_CHANGES="main.py oauth_metadata_fix.py" $S/deploy-hub-fold.sh stage $c $S
```

`EXPECTED_CHANGES` is the space-separated list of `app/*.py` files this release changes relative to the live hub. New
files count. Leave it unset only for the original fold release.

Stage:
- records the live hub as the base (`$S/base_container`) and prints free memory;
- compares `app/` and **stops** on unexpected differences (exit 4);
- builds `mcpsubstrates-hub:$c` (live image + the commit's `app/`);
- copies the environment, carrying over the Picker settings and the full-Drive allow-list `IRIS_BROAD_DRIVE_USERS`
  unchanged (it prints the list: check it);
- starts `mcpsubstrates-hub-$c` beside the live one, unrouted, with 320 MB memory;
- runs private checks against it (health, dashboard, Picker asset, themed login, Picker config needs auth);
- unpacks the site into Caddy's data volume (keeping `site.prev`) and writes and validates `$S/hub.Caddyfile`;
- saves the live Caddyfile as `$S/before.Caddyfile`.

Memory: on the e2-micro two hubs run side by side for a few minutes. Expect free memory to drop by about 100 MB.
Below roughly 150 MB available, stop and investigate before promoting.

## 3. Promote

```bash
$S/deploy-hub-fold.sh promote $c $S
```

It refuses if the live Caddyfile changed since stage (re-stage), re-runs the private checks, waits out any Google
consent in progress, reloads Caddy, then runs the live checks: health, color header `hub-$c`, dashboard, login,
the HTML homepage, JSON for API clients on `/`, site assets, privacy page, OAuth resource metadata, Picker config 401.
**If any live check fails it restores the previous routes by itself** (exit 5).

Then check by hand:
- the dashboard in a browser (signed in): accounts, Choose Drive files;
- one connector, e.g. Claude or Gemini: reconnect if the release touched auth, then make one real tool call;
- `docker logs --since 10m mcpsubstrates-hub-$c` (the **new** container's name).

## 4. Retire

```bash
$S/deploy-hub-fold.sh retire $c $S
```

Stops (never removes) the previous hub and, on the first fold release, the old side containers. It refuses unless
the new routes are live, and keeps anything still routed. Prints free memory afterwards.

## Rollback

```bash
$S/deploy-hub-fold.sh rollback $c $S
```

Starts the containers `before.Caddyfile` routes to, waits for health, restores those routes and checks them. The new
hub is left running for diagnosis; stop it when done. To go back further than one release, use the stage directory
of the release you want to return *from*.

## After a release

- Update the block `dom1/context/blocks/domain1-iris-limited-drive-access.md` (or whatever block owns the work):
  live container, stage dir, what was checked.
- Keep the last two stage directories and stopped hubs. Remove older ones (`docker rm`, `docker image rm`) when the
  release has run clean for a few days.
- Refresh the tool counts if discovery changed ([TESTING-TO-PRODUCTION.md](TESTING-TO-PRODUCTION.md#refresh-the-tool-counts)).

## Release log

| Date | Commit | Changes | Stage dir |
|---|---|---|---|
| 2026-12-09 | `fead9ef` | Fold: one hub, site from Caddy, Picker in hub, testers `drive.file` only | `/var/tmp/hub-fold.Z6d9lp` |
| 2026-12-09 | `7406f7f` | Registration grants all scopes; anonymous `/mcp` gets 401 + `resource_metadata` | `/var/tmp/hub-rel.Y60sdl` |
| 2026-12-10 | `7285424` | Issuer without trailing slash in discovery (Gemini connects) | `/var/tmp/hub-rel.9LYnDf` |
| 2026-12-10 | `ac4c320` | Login pages escape URL/form values; Request access + Create account links; dashboard logs out on 401; site from `mcpsubstrates-site` tag `v2026.12.0` | `/var/tmp/hub-rel.HDVh3w` |
| 2026-12-10 | `88023f0` | Calendar update/delete, all-day, colour, description, location (Iris); write gate covers them; Iris overlay in the script; Sol's undeployed `appendMode` shipped | `/var/tmp/hub-rel.1Itsbz` |
| 2026-12-10 | `a42c4fb` | Prepared Drive sets (walk folders, already-granted check, Picker batches of 100); new table `prepared_drive_sets` | |
| 2026-12-10 | `9c63094` | Iris creates on one account are queued for the login's other limited accounts; Dismiss waiting; Rebuild keeps waiting items; site `v2026.12.2` | |
| 2026-12-10 | `8cd6008` | New files are queued only for sibling accounts the item is shared with (permissions read with the creator's access; fallback: all) | `/var/tmp/hub-rel.i3fGBz` |
