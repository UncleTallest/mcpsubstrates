# Iris
Iris exposes Google Drive and Sheets through the `iris_drive_*` and `iris_sheets_*` tools. MCPSubstrates stores a Google refresh token per connected account. Every tool call should include the intended account’s full Google email.
## Connect and verify
1. Sign in to the MCPSubstrates dashboard. On the Iris card, start Google consent and choose the Google account you want to use. Your hub login and the connected Google account may differ. [Dashboard](https://mcpsubstrates.uncletallest-productions.org/dashboard)
2. Call `iris_drive_list` with your Google email and the folder ID as `parentId`. To verify Sheets, call `iris_sheets_list_sheets` with the same account and a test spreadsheet ID. Check that the returned folder contents and tabs match what you see in Google.
3. If Iris returns `invalid_grant`, choose the same Google account again through the dashboard’s Google connect button and retry the read-only listing. In the earlier dashboard wording, **+ Add another Google account** also starts this reauthorization flow. If needed, disconnect only the affected account and reconnect it.
## Release checks
The Iris release and regression report shared with the testing cohort records the rollout status for account shorthand, revised reconnect wording, larger responses, folder shortcuts, and folder-relative inputs. Run those vectors against the deployed connector after each release. Keep writes in a disposable test folder or Sheet.
MCPSubstrates owns account selection, OAuth consent, and token injection. Check Google test-user access separately from hub enrollment. Before public rollout, verify the scopes and publishing setup documented in the release guide. [Testing and production readiness](../TESTING-TO-PRODUCTION.md)
