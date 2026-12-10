# Remaining work after the December 8 Iris release
The deployed release verified account selection, reconnect wording, shortcut and anchored listings, an 86,721-byte text round-trip, and a Sheets write/read. The roughly 1.09 MiB synthetic binary passed the release-image subprocess test. The cohort's shared Iris regression report holds the production evidence.
## Deployment and pilot
- Rehearse the private green candidate on the host with an existing authorized account. Then implement the state handoff, Caddy traffic switch, and rollback. Make the native SQLite build and ABI check part of the regular image pipeline. [Blue-green guide](BLUE-GREEN.md)
- Before adding testers, verify that non-admin accounts cannot discover, enable, or call the operator's Argus instance. Check outbound destination controls for Forgejo and Obsidian. [Pilot guide](TESTING-TO-PRODUCTION.md#five-person-iris-pilot)
- Complete the live folder-relative mutation vector using disposable fixtures. Verify the original ZIP end-to-end or use a comparable disposable Drive ZIP.
## Iris fixes and features
- Extract common Google client and refresh logic for Drive, Sheets, and later backends. Preserve the hub-injected versus standalone credential boundary.
- Add native Docs read, create, and edit workflows. Verify Markdown MIME and blank-line preservation, formatting-safe native edits, and append behavior. Address the misleading `folderId` input to Drive listing.
- Define large-file transfer outside inline tool results, with bounded Drive ranges or authenticated download references. Binary upload remains open.
- Add per-account incremental consent and verified scope metadata. Preserve working offline grants when Google omits a replacement refresh token. Use the current full Drive grant for the proposed Docs methods and use a narrow Photos workflow to exercise new-scope consent.
- Track Sheets formatting separately. Calendar is the leading next backend after Docs and pilot readiness, starting with explicit, read-only calendar selection.
