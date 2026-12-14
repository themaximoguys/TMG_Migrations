# Roadmap

## Phase 1 — done
Scaffold, migration spec + runner (`tools/migrate.py`), offline CI, read-only PR dry run, end-to-end
tests against a fake Manage API, docs, example migration. Environment bootstrap + preflight
(`bootstrap.yml`), rules file with validator warnings, agent instructions, `tools/setup.sh`.

## Phase 2 — tenant writes (build after approval)
- `deploy-dev.yml`: on merge to `main`, `migrate.py apply` for changed migrations on DEV through
  environment `dev` (writer API key). Uploads `.maxdev/` backups and receipts as artifacts.
- `promote.yml`: `workflow_dispatch` (migration id + target) and release tags. Environments `test`
  and `prod` with required reviewers (prod: 2 reviewers, tag-only deployment, wait timer). Always
  `plan` then `apply` in one job; stops on any FAILED row.
- Migration ledger: record applied migrations per environment so nothing is applied twice to
  TEST/PROD and the order dev → test → prod is enforced.

## Phase 3 — operations
- `drift.yml`: nightly read-only diff of `src/` vs each environment; opens/updates an issue.
- `dm-package.yml`: manual Migration Manager package create + download as an artifact.
- `release.yml`: tag → release notes listing the migrations included.
- Slack/Teams notification on promotion.
