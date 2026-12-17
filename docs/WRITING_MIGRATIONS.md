# Writing a migration

Read [RULES.md](RULES.md) first. The target environment must be bootstrapped
(`migrate.py bootstrap` / `preflight`) before a plan can pass.

**Shortcut for config:** run the **capture** workflow (migration id + items such as
`domain:TMGPRIORITY autoscript:WO.SAVE apprights:GROUP/WOTRACK`, and/or one data export). It extracts read-only from DEV, writes the spec for a new
migration, and opens a draft PR from branch `migration/<ID>`; continue at step 3 on that branch, and push a
commit so `ci` and `plan` run (see [CI.md](CI.md)). Locally: `python3 tools/migrate.py capture ID "ITEMS"`.

1. `cp -r migrations/_TEMPLATE migrations/MIG-0042-WO-EMAIL`. The folder name must match
   `MIG-NNNN[-UPPER-CASE-NAME]`, and `id:` must equal it.
2. Put Maximo artifacts under `src/` (extract them from DEV with
   `python3 -m maxdev extract TYPE NAME --env dev`) and list them under `config:` with maxdev
   manifest syntax: `- domain: X`, `- object: WORKORDER`, `- autoscript: [A, B]`, `- path: src/...`.
3. Data goes in the migration folder (`./data/*.csv` or `.json`). Every load needs `os:` (an object
   structure usable over REST) and `key:` (columns that identify a record). Validation fails on
   missing or duplicate keys, because a load without a reliable key creates duplicates.
   `all_or_nothing` defaults to `true` (whole batch commits or none does).
4. Migration Manager packages: run the **dm-package** workflow (or locally
   `python3 tools/migrate.py dm-package download PKGDEF ID --env dev`; see [CI.md](CI.md)), copy the zip to
   `./packages/PKG.zip`, then `dm: [{zip: ./packages/PKG.zip}]`. Prefer `config:` where the type is supported; DM is for
   what REST cannot reach.
5. Fill `manual:` (Apply Configuration Changes, mobile re-sign, …) and `rollback:` (required).
6. `python3 tools/migrate.py validate MIG-0042-WO-EMAIL`, then open a PR. The **plan** comment shows
   what would change on DEV.

Paths starting with `./` are relative to the migration folder; other paths are relative to the repo root.

## Rules

- No unrestricted data dumps; extract with `--where` / `--limit`.
- No secrets, environment files or personal data beyond what the migration requires.
- One migration per business change; keep it small enough to roll back.
- Never change a migration after it has reached TEST or PROD — add a new one.
