# slots/: the containers running beside the hub (captured 2026-12-09)

> **Superseded on this branch (12-09, second commit):** the hub now serves the dashboard and its assets from
> `app/static/`, the Picker endpoints from `app/iris_picker.py`, and the themed sign-in pages straight from
> `app/login.py`. One hub container can replace `iris-limited-opt-in`, `account-appearance`, `site-auth` and
> `website-theme` once deployed. Keep this folder until that deploy has run clean, then delete it.

This folder records, file for file, the extra application containers that were serving MCPSubstrates when the
`iris-limited-opt-in` branch was cut. Codex built them 12-07 to 12-09 as layered images and never committed them.
The capture comes from the live images (pulled out of the VM) and the build folders. It is a record to work from,
not the target design. The next step folds these into the hub itself, so one application container serves
everything and the slots go away.

| Folder | Live container | What it does |
|---|---|---|
| `iris-limited/` | `mcpsubstrates-iris-limited-opt-in` | Dashboard, Google Drive Picker, and Google consent start and `iris2-` callbacks. `picker_app.py` wraps the hub's `app/` and adds `/servers/iris/picker/*`. The opt-in is admin-only while `IRIS_LIMITED_OPT_IN_ADMIN_ONLY=1` |
| `account-appearance/` | `mcpsubstrates-account-appearance` | Hub sign-in, registration and token routes, with `login.py`'s HTML rewritten at import to add the day and night theme |
| `drive-file-consent/` | (base of `mcpsubstrates-drive-file-pilot`, rollback only) | Google OAuth router without MCP tool discovery |

The hub changes these slots need are in `app/` on this branch: `limited_drive.py` (new), `google_oauth.py`
(limited and migration consent), `google_scopes.py` (`calendar_owned_write`), and the matching label in `main.py`.
`app/login.py` keeps this repo's newer wording ("from the app you were using"), not the image's "from Claude".

**Image chain (as built on the host):** `mcpsubstrates-calendar:20261208-1` → `drive-file-pilot:20261209-1`
(`drive-file-consent/`) → `iris-limited-opt-in:20261209-1` (`iris-limited/Dockerfile`). Rebuilding from this repo
alone needs the hub image built from `app/` first. The `FROM` lines name host-local tags.

**Not here, on purpose:** the public website (`/`, `/privacy` and their assets). It moves to its own repo, owned by
MoAS, in `Museum/Fabrica/uncletallest-productions/mcpsubstrates-site`. The live Caddy routes are in
`deployment/Caddyfile.live-20261209`.

**Checks:** `check_candidate.py` and `check_migrated.py` take their accounts from the environment
(`CHECK_ACCOUNT`, `CHECK_FEATURES` as a comma list, `CHECK_PILOT_USER`, `CHECK_PILOT_ACCOUNT`). Pass them with
`docker exec -e ...`. `test_rollout.py` runs offline inside the opt-in image.

Secrets are not committed. The containers read `/opt/mcpsubstrates/mcpsubstrates/.env` and a separate `picker.env`
on the host.
