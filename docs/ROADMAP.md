# Roadmap

## Phase 1 — done
Scaffold, migration spec + runner (`tools/migrate.py`), offline CI, read-only PR dry run, end-to-end
tests against a fake Manage API, docs, example migration. Environment bootstrap + preflight
(`bootstrap.yml`), rules file with validator warnings, agent instructions, `tools/setup.sh`.

## Phase 2 — done (2026-12-14): tenant writes
- `deploy-dev.yml`: on merge to `main`, every migration targeting dev goes gate (skip if already applied) → plan →
  apply → tag `applied/dev/<ID>`. One DEV writer at a time; receipts/backups uploaded (90 days).
- `promote.yml`: manual (migration, target). Gate (no secrets) → read-only plan on the target →
  reviewer approval → gate re-check + fingerprint match → apply → tag `applied/<env>/<ID>`.
  PROD only from a `v…` release tag, strict validation. Receipts kept 365 days.
- Ledger (`tools/ledger.py`): fingerprints + git tags; enforces R-05 order and R-08 immutability.

## Phase 3 — operations
- ✅ `drift.yml` (2026-12-17): nightly read-only check per environment of live config vs the version the
  ledger recorded (`migrate.py drift`); one `drift` issue per environment, opened/updated/closed.
- ✅ `dm-package.yml` (2026-12-17): manual Migration Manager package create on DEV (ticked = write) and
  read-only download as a verified zip artifact (`migrate.py dm-package`). Not yet run on a real tenant.
- ✅ `release.yml` (2026-12-17): a `v…` tag creates a GitHub release; its notes list the migrations changed
  since the previous release, their dev/test/prod state and the PROD gate decision (`migrate.py release-notes`).
  Offline, no secrets.
- ✅ `capture.yml` (2026-12-17): manual read-only extract of config from DEV into `src/` + migration spec on
  branch `migration/<ID>`, gitleaks before commit, draft PR (`migrate.py capture`). App rights (GROUP/APP) and one
  keyed data export per run included. Not yet run on a real tenant.
- Slack/Teams notification on promotion.
