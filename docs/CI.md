# CI/CD setup

## Workflows

| File | Trigger | Secrets | Purpose |
|---|---|---|---|
| `ci.yml` | push to `main`, every PR | none | tests, validate, lint, actionlint, gitleaks |
| `bootstrap.yml` | manual (target, apply) | `<target>-readonly`, then `<target>` | doctor + dry run; apply after approval |
| `deploy-dev.yml` | push to `main` (migrations/src), manual | `dev` | reconcile: every dev migration → gate (skip if DEV has this fingerprint) → plan → apply → tag |
| `promote.yml` | manual (migration, target) | `<target>-readonly`, then `<target>` | gate → plan → approval → apply → tag |
| `plan.yml` | every PR, manual | `dev-readonly` environment | read-only dry run vs DEV for the migrations the PR touches (none → passes), PR comment |
| `drift.yml` | nightly 05:17 UTC, manual (env) | `<env>-readonly` | live config vs ledger per environment; `drift` issue opened/updated/closed (see below) |
| `dm-package.yml` | manual (pkgdef, create, package id) | `dev` (create), `dev-readonly` (download) | Migration Manager package from DEV → verified zip artifact (see below) |
| `release.yml` | push of a `v…` tag, manual (tag) | none | GitHub release with notes: migrations in the release + PROD readiness (see below) |
| `capture.yml` | manual (migration, items) | `dev-readonly` | DEV config → `src/` + spec on branch `migration/<ID>`, draft PR (see below) |

`plan.yml` uses `pull_request` (not `pull_request_target`), so forks never get secrets, and it forces
`MAXIMO_PROTECTED=true`, so the engine refuses any write even if a command asked for one.

### Pipeline guard rails (checked by `tests/test_workflows.py`)

- Workflows that talk to Maximo set `defaults.run.shell: bash` (= `bash -eo pipefail`). GitHub's default
  is `bash -e`, under which `migrate.py apply … | tee apply.txt` passes even when the apply FAILED and
  the next step would record it in the ledger.
- Every job holding writer secrets (`deploy-dev`, `promote` apply, `bootstrap` apply) queues on the
  concurrency group `maximo-<env>`: one writer per environment, never cancelled mid-apply.
- `deploy-dev` reconciles instead of deploying only its push's diff. GitHub cancels a *pending* run when
  a newer one queues behind it; the newer run still picks up the cancelled run's migrations.
- `promote` re-checks the gate after approval and applies only on a fresh `APPLY` (not `SKIP`).
- Tenant jobs check their environment secrets first and stop with a message naming the environment.

## One-time GitHub setup

1. **Environment `dev-readonly`** (Settings → Environments):
   - Secrets: `MAXIMO_BASE_URL` (…/maximo), `MAXIMO_API_KEY` (API key of a *read-only* integration
     user), `MAXDEV_LICENSE` (licence key text).
   - Variable (optional): `MAXIMO_VERIFY_TLS=false` only for lab clusters with self-signed certs.
   For bootstrap, also create `test-readonly` / `prod-readonly` (read-only keys) and `dev` / `test` /
   `prod` (writer keys, **required reviewers**; prod: deployment tags `v*` only).
2. **Branch protection on `main`** (a ruleset; see the current state below): require PRs, 1+ approval, CODEOWNERS review, and status checks
   `tests (py3.10)`, `tests (py3.12)`, `validate migrations`, `lint workflows`, `secret scan`, `plan`.
   Disallow force pushes.
3. **CODEOWNERS**: create teams `maximo-devs` and `maintainers` in the org, or edit `.github/CODEOWNERS`.
4. **Actions settings**: default workflow permissions = read (each workflow asks for what it needs).
5. **Network**: GitHub-hosted runners must reach the Manage route. If the tenant uses an IP
   allow-list, add GitHub's published Actions ranges or switch `runs-on` to a self-hosted runner.

If the `dev-readonly` secrets are missing, `plan.yml` passes with a warning and skips the tenant step,
so the repo works before credentials exist.

## Environments and approvals (Phase 2)

| Environment | Secrets | Protection rules |
|---|---|---|
| `dev-readonly` | read-only API key | deployment branches: protected branches + PR refs (read-only by `MAXIMO_PROTECTED=true`) |
| `test-readonly`, `prod-readonly` | read-only API key | deployment branch `main` + tags `v*` (`main` is needed for the nightly drift check; the PROD *writer* environment `prod` stays tags-only) |
| `dev` | writer API key | deployment branch `main` only; reviewers optional |
| `test` | writer API key | **required reviewers (1+)**, deployment branch `main` + tags `v*` |
| `prod` | writer API key | **required reviewers**, prevent self-review, deployment **tags `v*` only**, wait timer (e.g. 10 min) |

GitHub environment approval needs **one** approval from the listed reviewers (up to 6 people/teams);
it has no "two approvals" setting. For a second pair of eyes on PROD, list only people who did not
author the migration and turn on *prevent self-review*.

### Current state of `themaximoguys/TMG_Migrations` (checked 2026-12-17)

The repo is **public**, under a **personal account** (not an organisation). It was recreated on
2026-12-17 with cleaned history; old PRs and Actions runs are gone. In place:

- all six environments, with the deployment branch/tag rules in the table above; **no secrets yet**;
- Actions: default workflow permissions **read**; runs from **all outside contributors** need approval.
  Fork PRs never receive secrets (`pull_request`, environment branch rules);
- rulesets (free for public repos):

  | Ruleset | Rule | Bypass |
  |---|---|---|
  | `main` | no deletion, no force push | none |
  | tags `v*` | only admins create, update or delete | repository admin |
  | tags `applied/test/**`, `applied/prod/**` | immutable: no update, no deletion (R-08) | repository admin |

Not in place yet (available now, see the list below):

- **required reviewers / wait timer on `test` and `prod`**. Public repos get them free. With one
  maintainer, the reviewer would approve their own runs; add a second person before relying on it;
- **PRs, reviews and required checks on `main`**: not set, because they would block the single
  maintainer's direct pushes. Turn on once there is a second reviewer;
- **`applied/**` creation limited to GitHub Actions**: GitHub only allows the GitHub Actions app as a
  bypass actor on organisation-owned repos. On this personal-account repo anyone with write access can
  create a ledger tag; DEV tags must stay movable for re-applies;
- **CODEOWNERS teams** (`maximo-devs`, `maintainers`) exist only in organisations; on this account the
  team entries in `.github/CODEOWNERS` have no effect.

**Decision (2026-12-14), still in force: DEV-only until approvals are configured.** Writer secrets go
only into `dev`. `test` and `prod` get no writer secrets, so `promote` stops at the read-only plan until
required reviewers are set on those environments.

**`dev-readonly` key must be truly read-only in Maximo.** That environment accepts PR branches (for
`plan`), so workflow code on any branch of this repo can reach it. `MAXIMO_PROTECTED` is a guard in our
code, not a permission; give the key's user a security group that only reads what migrations need.

Each environment needs `MAXIMO_BASE_URL`, `MAXIMO_API_KEY`, `MAXDEV_LICENSE`. Use a different
integration user per environment; never reuse a PROD key elsewhere.

**Licence.** `license.key` at the repo root is committed on purpose (decision 2026-12-17): a signed
maxdev licence (`TMG-MIGRATIONS-2026-001`, all hosts, last valid day 2027-01-16, then 14 grace days).
It is a time-limited token, not a credential — the signing key never enters this repo. The
`MAXDEV_LICENSE` environment secret, when set, takes precedence over the file. Renew both before expiry.

### These GitHub settings are the security boundary — not the workflow files

The checks inside the workflows (PROD only from a `v…` tag, the ledger gate) run from whatever ref
the workflow is started on. Someone who can push a branch or tag can change that copy of the
workflow, or push a fake `applied/...` tag that the gate would believe. They are guard rails
against mistakes. Writes are protected by these settings, all of which are **required**:

1. **Environment deployment rules** (table above). A ref not allowed by `prod` never receives the
   PROD writer secrets, whatever the workflow file says.
2. **Tag ruleset `v*`**: only maintainers may create tags; nobody may update or delete them.
3. **Tag ruleset `applied/**`**: create, update and delete restricted to the **GitHub Actions** app
   (bypass list), so only `deploy-dev` / `promote` can write ledger records. Without it, a forged
   `applied/dev/<ID>` tag would let a migration skip DEV. **Needs an organisation-owned repo**; here
   only `applied/test/**` and `applied/prod/**` are protected (immutable), see the current state above.
4. **Branch ruleset `main`**: PRs + reviews + required checks, no force push (see step 2 above).
   Here: no force push / deletion only, until there is a second reviewer.

`applied/dev/*` tags move when a migration is re-applied to DEV.

**Releasing to PROD:** after TEST is signed off, create a release tag (`git tag v2026.12.1 && git push
origin v2026.12.1`), then run **promote** with *Use workflow from → Tags → v2026.12.1* and target `prod`.

## Capture from DEV (`capture.yml`)

Starts a migration from what is already built in DEV. Inputs: the migration id, and the items and/or one
data export.

- **items**: `type:NAME[,NAME]` separated by spaces (types from `maxdev types`, at most 40 names, R-07).
  App rights: `apprights:GROUP/APP[,GROUP/APP]`. The options the group currently holds on each app
  (authorized only) are merged into `src/02-security/app-rights/GROUP.json`; apps already in that file are kept.
  Deploy is grant-only, so a captured file never revokes anything on TEST/PROD.
- **data** (`data_os`, `data_key`, `data_select`, `data_where`, `data_limit`): one object structure per run,
  written to `migrations/<ID>/data/<os>.json` and added to the spec as a keyed, all-or-nothing load.
  `where` is required (no unrestricted dumps) and limited to `attr = "value"` clauses (also `!=`, `<`, `>`, `<=`,
  `>=`, `in [..]`) joined by `and`, with at least one `=`/`in` clause that is not just `%`; structures
  holding credentials or people (person, user, labor, API keys, properties, endpoints…) and personal-data columns
  (email, phone, …) are refused; columns are explicit and must include the key; more rows than the limit
  (default 1000, max 5000, R-20) fails instead of truncating. Check the rows for personal data before the PR
  is marked ready.

The job:

1. extracts each item with `maxdev extract` using the **read-only** key (`dev-readonly`,
   `MAXIMO_PROTECTED=true`); a name not found on DEV fails the run;
2. new migration: writes `migrations/<ID>/migration.yaml` with the items as `config:` and `TODO`s for title,
   ticket, manual steps and rollback. Existing migration: the spec is **never rewritten**; items it does not
   list yet are named in the PR. A migration already applied to TEST or PROD is refused (R-08);
3. runs gitleaks on `src/` and the migration folder **before** committing;
4. commits to branch `migration/<ID>` (created from `main`, or continued if it exists; never `main`, never
   forced) and opens a draft PR into `main`, or comments on the open one.

**Trust:** the code that runs (`tools/`, `maxdev/`, `requirements.txt`) always comes from `main`; the
branch is read as data only (`src/`, `migrations/`), and the commit is built in a separate worktree. Only the
push and PR steps get the token (`persist-credentials: false`). The run is refused unless started from `main`.
Note: `dev-readonly` must accept PR refs for `plan`, so its key must really be **read-only** in Maximo:
`MAXIMO_PROTECTED` is a guard in our code, not a permission.

A PR opened with the workflow token does not start other workflows (GitHub rule). Fill in the `TODO`s and
push: that commit starts `ci` and `plan` as for any PR. Review the extracted files before marking the PR
ready; remove fields you do not mean to move.

## Release notes (`release.yml`)

Pushing a `v…` tag creates a GitHub release for it. Its notes
(`python tools/migrate.py release-notes <tag>`, offline, on a checkout of the tag) list:

- the migrations whose inputs changed since the previous `v…` tag that is an ancestor of this one
  (the first release lists every migration);
- per migration: title, ticket, fingerprint, ledger state on dev/test/prod (`current`, `OUTDATED`, `-`)
  and what the PROD gate would decide now. `BLOCK` (for example *not applied to test yet*) means
  promote will refuse it: fix that before promoting;
- manual steps and rollback.

The states are a snapshot from when the notes were made. To refresh them after promoting, run
**release** manually with the tag: the existing release is edited, not duplicated. The workflow holds no
Maximo secrets and no GitHub Environment; its only write is the release (`contents: write`). Spec text is
escaped, and `@handles` are put in code so the notes never notify anyone.

## Drift (`drift.yml`)

Each night, for dev, test and prod, `python tools/migrate.py drift --env <env>` compares live Maximo
config with the version the ledger recorded there (`applied/<env>/<ID>`). Read-only key, forced
`MAXIMO_PROTECTED=true`. Per migration:

| State | Meaning | Drift? |
|---|---|---|
| `in-sync` | recorded version is current and every config file matches live | no |
| `drift` | a config file differs from live or is missing there: changed in Maximo outside a migration | **yes** |
| `pending` | the repo has a newer version than the one recorded (deploy/promote not done yet) — not compared | no |
| `not-applied` | no record on this environment | no |
| `error` | a file could not be compared, or the environment was unreachable | job fails |

Only `config:` is compared. `data:` rows are not: users change those records as normal work. One issue
per environment (`Configuration drift: <env>`, label `drift`) is opened or updated on drift/error and
closed when the environment is clean again. The issue and job summary list migrations, files and
states only; diffs and (redacted) error details are only in the `drift-<env>` artifact, kept 30 days,
because issues are permanent and e-mailed and live config can hold sensitive values. An environment
with no read-only secrets is skipped with a notice. Fixing drift: capture a wanted change in a **new** migration (R-08); otherwise re-apply (DEV:
deploy-dev; TEST/PROD: new migration + promote).

## Migration Manager packages (`dm-package.yml`)

For areas REST cannot reach (R-17). Source is DEV only (DEV-only decision). Two steps, because the
`dm create` response has **not yet been seen from a real tenant** (upstream `docs/COVERAGE.md`), so the
workflow does not guess where the package id is:

1. Run **dm-package** with the package definition and *create* ticked. This **writes to DEV** (queues on
   the `maximo-dev` lock). The redacted response is in the `dm-create-<PKGDEF>` artifact.
2. Run it again with the package id (from that response or Maximo's Migration Manager app), *create*
   unticked. Read-only: the zip is checked (readable, not empty) and uploaded as `dm-<PKGDEF>-<ID>` with
   its sha256 and entry list.
3. Put the zip in `migrations/<ID>/packages/`, reference it with `dm:`, open a PR. It is then planned,
   deployed and promoted like any migration. This workflow never uploads or deploys a package.

## Local parity

`git config core.hooksPath .githooks` runs the same offline gate before every push.
