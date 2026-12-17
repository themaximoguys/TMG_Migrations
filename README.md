<div align="center">

<a href="https://themaximoguys.ai"><img src="docs/assets/themaximoguys-logo.png" alt="TheMaximoGuys logo" width="120" style="border-radius:16px"/></a>

# 🚚 TMG Maximo Migrations

### Promote IBM Maximo (MAS 9 Manage) configuration, data and Migration Manager packages through GitHub, API-only

[![ci](../../actions/workflows/ci.yml/badge.svg)](../../actions/workflows/ci.yml)
[![plan](../../actions/workflows/plan.yml/badge.svg)](../../actions/workflows/plan.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-22c55e)](LICENSE)

</div>

A stand-alone repository where **one folder = one migration**. Every migration is reviewed in a pull
request, dry-run against DEV automatically, and promoted DEV → TEST → PROD by GitHub Actions.
Every Maximo call goes through Maximo's REST API (`/maximo/api/os/...`) via the vendored
[`maxdev`](maxdev/ENGINE_VERSION) engine — never direct database access.

## How a migration flows

```
 branch ──► PR ──► ci (offline gate) ──► plan (read-only dry run vs DEV, posted on the PR)
                                              │
                         review + merge ◄─────┘
                                              │
              deploy-dev (on merge) ──► promote test ──► promote prod (release tag)
                     each: gate (ledger) → plan → approval → apply → record tag
```

| Step | What runs | Touches Maximo? |
|---|---|---|
| `ci.yml` | unit + end-to-end tests (fake Maximo API), migration validation, script lint, YAML/JSON parse, workflow lint, secret scan | No |
| `bootstrap.yml` | manual, per environment: read-only doctor + dry run; writes only if ticked **and** the environment's reviewers approve | Gated writes |
| `plan.yml` | `ping`, config `diff`, deploy / DM upload / data load **dry runs** against DEV, PR comment + report artifact | Read-only (forced `MAXIMO_PROTECTED=true`) |
| `deploy-dev.yml` | on merge to `main`: every migration targeting dev → gate (skips what DEV already has at this fingerprint), plan, apply, tag `applied/dev/<ID>` | DEV writes |
| `promote.yml` | manual (migration, target): gate → read-only plan → **reviewer approval** → apply → tag `applied/<env>/<ID>`. PROD only from a `v…` release tag | Gated writes |
| `drift.yml` | nightly + manual, per environment: live config vs the version the ledger recorded there; one `drift` issue per environment, opened/updated/closed automatically | Read-only (forced `MAXIMO_PROTECTED=true`) |
| `dm-package.yml` | manual: create a Migration Manager package on DEV (only if ticked — writes) and/or download one as a verified zip artifact (read-only) | DEV writes on create only |
| `release.yml` | on a `v…` tag (or manual, to refresh): GitHub release whose notes list the migrations changed since the previous release, their dev/test/prod state and the PROD gate decision | No |
| `capture.yml` | manual (migration, items): extract config from DEV into `src/`, write/refresh the migration spec, secret scan, push branch `migration/<ID>`, open a draft PR | Read-only (forced `MAXIMO_PROTECTED=true`) |
| Phase 3 (rest) | notifications | See [docs/ROADMAP.md](docs/ROADMAP.md) |

**Status (2026-12-17):** public repo; no environment has secrets yet. `test`/`prod` get writer keys only
once required reviewers are set on them (DEV-only decision), so "approval" steps above do not pause yet.
Rulesets: no force push/deletion on `main`, `v*` tags admin-only, TEST/PROD ledger tags immutable.
Details and what is still open: [docs/CI.md](docs/CI.md#current-state-of-themaximoguystmg_migrations-checked-2026-12-17).

### Ledger

Every successful apply is recorded as an annotated git tag `applied/<env>/<ID>` holding a
**fingerprint** (sha256 of the spec, data, DM zips and every config file it deploys). The gate
refuses to promote anything the previous environment did not get byte-for-byte, refuses to change
a migration already on TEST/PROD (R-08), and skips what is already applied.
`python3 tools/migrate.py status` shows which version is where.

## Layout

```
migrations/
  _TEMPLATE/migration.yaml        copy this to start
  MIG-0001-EXAMPLE/
    migration.yaml                config + dm + data + manual + rollback
    data/locations.csv            data rows (CSV or JSON), keyed upsert
src/                              Maximo artifacts, one file per record (same layers as TMG_Max_Dev)
maxdev/                           vendored engine (maxdev/ENGINE_VERSION; refresh with tools/sync_engine.sh)
tools/migrate.py                  list | validate | preflight | bootstrap | plan | apply | status | gate | record | changed | drift | dm-package
tools/setup.sh                    developer bootstrap for a fresh clone
docs/RULES.md                     development and migration rules (R-01…R-24)
tests/                            offline + end-to-end tests
tools/ledger.py                   fingerprints, applied/<env>/<ID> tags, promotion gate
tools/drift.py                    read-only drift check: live config vs ledger (migrate.py drift)
tools/dm_package.py               Migration Manager package create (DEV write) / verified download
.github/workflows/                ci.yml, plan.yml, bootstrap.yml, deploy-dev.yml, promote.yml, drift.yml, dm-package.yml
docs/                             CI setup, writing migrations, roadmap
```

## Rules — read first

[docs/RULES.md](docs/RULES.md) lists the basics (R-01…R-24): API only, plan before apply, DEV → TEST → PROD,
keyed data loads, no personal data, Apply Configuration Changes, and more. `validate` prints a
warning naming the rule whenever a migration breaks one (`--strict` turns warnings into failures),
and coding agents are told to warn you before acting.

## Bootstrap

1. **Your clone:** `tools/setup.sh` — venv, dependencies, git hooks, offline tests.
2. **Each environment, once:** make the REST API able to reach every area migrations use
   (auth apps on IBM structures, `TMG*` clones where IBM has none, export script) — the same
   predeployment as TMG_Max_Dev:
   ```bash
   python3 tools/migrate.py bootstrap --env dev               # dry run + doctor
   python3 tools/migrate.py bootstrap --env dev --apply --yes # writes — with approval
   python3 tools/migrate.py preflight --env dev               # every structure a migration needs: ok?
   ```
   Or run the **bootstrap** workflow from the Actions tab. Every `plan`/`apply` repeats the
   preflight and stops with `NOT-READY` before writing anything if a structure is closed.

## Quick start

```bash
tools/setup.sh

python3 tools/migrate.py list
python3 tools/migrate.py validate                                # offline
# copy environments/.env.example to environments/.env.dev and fill in URL + API key (git-ignored)
python3 tools/migrate.py plan MIG-0001-EXAMPLE --env dev         # read-only dry run
python3 tools/migrate.py apply MIG-0001-EXAMPLE --env dev --yes  # live write — with approval only
```

A migration runs in a fixed order: **config** (deployed by layer, read back and compared) → **dm**
(Migration Manager package upload) → **data** (BULK keyed upsert, all-or-nothing by default).
Any failure stops the run and exits non-zero; manual steps are always printed. Reports land in
`.maxdev/reports/` (uploaded as CI artifacts).

## Docs

- [Rules](docs/RULES.md)
- [Writing a migration](docs/WRITING_MIGRATIONS.md)
- [CI/CD setup — GitHub Environments, secrets, branch protection](docs/CI.md)
- [Roadmap — Phase 2 and 3 pipelines](docs/ROADMAP.md)
- [Security](SECURITY.md)

## Licence

MIT — see [LICENSE](LICENSE) and [NOTICE](NOTICE). Connecting to Maximo needs a TheMaximoGuys
licence key (`MAXDEV_LICENSE`). Support: support@themaximoguys.ai.
