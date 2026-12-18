# Development and migration rules

Read this before your first migration. `python3 tools/migrate.py validate` checks the rules marked
**[checked]** and prints a warning that names the rule (`R-07: ...`). Warnings do not fail CI;
`validate --strict` makes them fail (use it for migrations headed to PROD). Errors always fail.

Coding agents (Claude Code, Codex, Copilot, Gemini) must tell the user about any rule a request
would break *before* doing the work. See [AGENTS.md](../AGENTS.md).

## Safety

| ID | Rule |
|---|---|
| R-01 | **API only.** Every Maximo read and write goes through the REST API (`/maximo/api/os/...`) via `maxdev`. No SQL, no direct database access, no hand-edited DB rows. |
| R-02 | **Never bypass protection.** `MAXIMO_PROTECTED=true` environments refuse writes. Do not work around it with curl, another client or an automation script. |
| R-03 | **Secrets stay out of Git.** Credentials live only in GitHub Environment secrets or git-ignored local environment files. Never paste API keys in specs, data files, PRs or logs. Exception: the signed maxdev licence `license.key` is committed on purpose (2026-12-17); it is not a credential. |
| R-04 | **Plan before apply.** Never apply to an environment what you have not planned (dry-run) on that same environment. Read the plan output; a FAILED row means stop. |
| R-05 | **Promote in order: DEV → TEST → PROD.** Never skip an environment. PROD only from a release tag, with reviewer approval. **[enforced]** by the ledger gate: the previous target must have applied the same fingerprint. |
| R-06 | **Bootstrap each environment once, first.** `migrate.py bootstrap --env X` then `preflight` must show every structure `ok`. A `NOT-READY` row means the REST door is closed; fix it, don't work around it. |

## Writing migrations

| ID | Rule |
|---|---|
| R-07 | **One migration = one business change**, small enough to roll back. **[checked]** warns above 40 config files. |
| R-08 | **Immutable after TEST.** Never edit a migration that has reached TEST or PROD; add a new one that corrects it. **[enforced]** by the ledger gate. |
| R-09 | **Rollback is specific.** Say how to undo it on each target. "Restore backup" alone is not a rollback for data. |
| R-10 | **Ticket for anything beyond DEV.** **[checked]** warns when `targets` includes test/prod and `ticket` is empty. |
| R-11 | **Manual steps are listed, never assumed.** Anything the API cannot do goes in `manual:`. |

## Configuration

| ID | Rule |
|---|---|
| R-12 | **Database Configuration needs Apply Configuration Changes.** Object/attribute changes are pending until applied (may need Admin Mode, which logs users out). **[checked]** warns when `config` has an `object` and `manual` does not mention it. |
| R-13 | **Admin Mode only in an agreed window.** It disconnects users. Get explicit approval and schedule it. |
| R-14 | **App Designer is an additive merge.** `--force-replace` overwrites the whole screen and needs explicit approval. **[checked]** warns on `appxml` so the reviewer looks at the screen diff. |
| R-15 | **Automation scripts follow TMG standards.** `maxdev lint` clean; one script per launch point; do not overwrite a script another team owns. |
| R-16 | **Mobile (MAF) apps need re-signing.** Changes shown on Maximo Mobile need the app re-signed in Application Configuration — a manual step. |
| R-17 | **Prefer REST config over Migration Manager.** Use `dm:` only for what REST cannot reach. **[checked]** warns when `dm` is used. |

## Data

| ID | Rule |
|---|---|
| R-18 | **Every load has a key.** Rows are matched on `key` and updated, otherwise added. No key = duplicates. **[checked, error]** |
| R-19 | **All-or-nothing by default.** A half-loaded batch is worse than none. **[checked]** warns when `all_or_nothing: false`. |
| R-20 | **Keep loads reviewable.** **[checked]** warns above 5,000 rows in one file; split by site or batch, and plan each. |
| R-21 | **No personal data unless required.** **[checked]** warns on columns that look personal (email, phone, birth date, SSN, home address). If needed, say why in the PR. |
| R-22 | **Mind the org/site.** Site-level objects need `siteid` (and usually `orgid`) in the key and data. **[checked]** warns when site-level objects are loaded without `siteid` in `key`. |
| R-23 | **No unrestricted extracts.** Extract with `--where`/`--limit`; never dump whole tables from a client tenant. |
| R-24 | **Status changes are not plain updates.** Changing a record's status may need the change-status action, not a field write. Plan shows it; verify on DEV. |
