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

```mermaid
flowchart LR
    subgraph AUTHOR["1 · Author"]
        direction TB
        CAP["capture<br/><i>manual · DEV read-only</i><br/>extract config / app rights / data"]
        HAND["write by hand<br/>migrations/#lt;ID#gt;/ + src/"]
        BR["branch migration/#lt;ID#gt;<br/>(draft PR)"]
        CAP --> BR
        HAND --> BR
    end

    subgraph REVIEW["2 · Pull request"]
        direction TB
        CI["ci<br/>tests · validate · lint<br/>actionlint · gitleaks"]
        PLAN["plan<br/>dry run vs DEV<br/>comment on the PR"]
        MERGE{"review<br/>+ merge"}
        CI --> MERGE
        PLAN --> MERGE
    end

    subgraph DEV["3 · DEV"]
        DD["deploy-dev<br/><i>on merge to main</i>"]
    end

    subgraph REL["4 · Release"]
        TAG["tag v…<br/><i>admins only</i>"]
        RN["release<br/>notes + PROD readiness"]
        TAG --> RN
    end

    subgraph PROMOTE["5 · Promote · manual"]
        direction TB
        PT["promote → test<br/><i>from main or v…</i>"]
        PP["promote → prod<br/><i>from a v… tag only</i>"]
        PT --> PP
    end

    BR -- "push a commit" --> REVIEW
    MERGE --> DD
    DD --> PT
    DD -.-> TAG
    TAG -.-> PP

    DRIFT[["drift<br/><i>nightly 05:17 UTC</i><br/>live vs ledger → issue"]]
    DD -. watched by .-> DRIFT
    PP -. watched by .-> DRIFT

    classDef read fill:#e8f4fd,stroke:#1f78b4,color:#0b3d62
    classDef write fill:#fdecea,stroke:#c62828,color:#7f1d1d
    classDef offline fill:#eef7ee,stroke:#2e7d32,color:#1b4d1e
    class CAP,PLAN,DRIFT read
    class DD,PT,PP write
    class CI,RN,TAG,HAND,BR offline
```

<sub>🟦 reads Maximo (read-only key) · 🟥 writes Maximo (writer key, one writer per environment) · 🟩 no Maximo access</sub>

### What every write does

`deploy-dev` (each migration that targets dev) and `promote` (one migration, test or prod) run the
same steps. Nothing is written unless the gate says **APPLY**; `promote` checks the gate again right
before the write, because time passes while the run waits for approval.

```mermaid
flowchart LR
    G1{"gate<br/>(ledger)"} -- SKIP --> S(["already applied<br/>— nothing to do"])
    G1 -- BLOCK --> B(["stop + reason<br/>(R-05 / R-08)"])
    G1 -- APPLY --> P["plan<br/>read-only dry run<br/>on the target"]
    P -- deploy-dev --> W
    P -- promote --> A{"approval<br/><i>environment reviewers,<br/>once set on test/prod</i>"}
    A --> G2{"gate again"}
    G2 -- "not APPLY" --> B
    G2 -- APPLY --> W["apply<br/>config → dm → data"]
    W -- ok --> T["record tag<br/>applied/#lt;env#gt;/#lt;ID#gt;"]
    W -- failed --> F(["job fails<br/>no tag · backups + receipts<br/>kept as artifacts"])

    classDef write fill:#fdecea,stroke:#c62828,color:#7f1d1d
    classDef read fill:#e8f4fd,stroke:#1f78b4,color:#0b3d62
    class W,T write
    class P read
```

Inside `apply` the order is fixed: **config** (maxdev manifest, deployed layer by layer and read back),
then **dm** (Migration Manager packages), then **data** (keyed, all-or-nothing bulk loads). Manual steps
are printed, never skipped silently.

### Workflows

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

```mermaid
flowchart TD
    Q(["gate: migration ID → environment"]) --> T{"environment listed<br/>in the migration's targets?"}
    T -- no --> X1(["BLOCK<br/>not a target"])
    T -- yes --> PR{"previous environment<br/>(dev → test → prod)<br/>has this fingerprint?"}
    PR -- "not applied there" --> X2(["BLOCK · R-05<br/>promote in order"])
    PR -- "different version" --> X3(["BLOCK · R-05<br/>apply this version there first"])
    PR -- "yes / first target" --> C{"already applied<br/>here?"}
    C -- no --> OK1(["APPLY<br/>not applied yet"])
    C -- "same fingerprint" --> SK(["SKIP<br/>already applied"])
    C -- "different fingerprint" --> D{"environment<br/>is dev?"}
    D -- yes --> OK2(["APPLY<br/>dev is mutable"])
    D -- "no (test/prod)" --> X4(["BLOCK · R-08<br/>add a new migration"])

    classDef ok fill:#eef7ee,stroke:#2e7d32,color:#1b4d1e
    classDef no fill:#fdecea,stroke:#c62828,color:#7f1d1d
    classDef skip fill:#f3f3f3,stroke:#757575,color:#333
    class OK1,OK2 ok
    class X1,X2,X3,X4 no
    class SK skip
```

### Environments and keys

Each Maximo environment has two GitHub Environments: a **read-only** key for dry runs, drift and
capture, and a **writer** key for applies. Which branch or tag may reach each key is set in GitHub
(deployment rules), not in the workflow files — that is the security boundary.

| Key (GitHub Environment) | PR branches | `main` | tags `v…` | Used by |
|---|:---:|:---:|:---:|---|
| 🟦 `dev-readonly` | ✅ | ✅ | — | plan, capture, dm-package download, bootstrap check, drift |
| 🟦 `test-readonly` | — | ✅ | ✅ | promote plan, bootstrap check, drift |
| 🟦 `prod-readonly` | — | ✅ | ✅ | promote plan, bootstrap check, drift |
| 🟥 `dev` | — | ✅ | — | deploy-dev, bootstrap apply, dm-package create |
| 🟥 `test` | — | ✅ | ✅ | promote apply, bootstrap apply |
| 🟥 `prod` | — | — | ✅ | promote apply (release tags only) |

<sub>🟦 read-only key, `MAXIMO_PROTECTED=true` · 🟥 writer key, one writer at a time (`maximo-<env>` lock).
Today only `dev` will hold a writer key (DEV-only decision, see [docs/CI.md](docs/CI.md)).</sub>

## Layout

```
migrations/
  _TEMPLATE/migration.yaml        copy this to start
  MIG-0001-EXAMPLE/
    migration.yaml                config + dm + data + manual + rollback
    data/locations.csv            data rows (CSV or JSON), keyed upsert
src/                              Maximo artifacts, one file per record (same layers as TMG_Max_Dev)
maxdev/                           vendored engine (maxdev/ENGINE_VERSION; refresh with tools/sync_engine.sh)
tools/migrate.py                  list | validate | preflight | bootstrap | plan | apply | status | gate | record | changed | drift | dm-package | capture | release-notes
tools/setup.sh                    developer bootstrap for a fresh clone
docs/RULES.md                     development and migration rules (R-01…R-24)
tests/                            offline + end-to-end tests
tools/ledger.py                   fingerprints, applied/<env>/<ID> tags, promotion gate
tools/drift.py                    read-only drift check: live config vs ledger (migrate.py drift)
tools/dm_package.py               Migration Manager package create (DEV write) / verified download
tools/capture.py                  read-only extract from DEV into src/ + spec (migrate.py capture)
tools/release.py                  release notes for a v… tag (migrate.py release-notes)
.github/workflows/                ci, plan, bootstrap, deploy-dev, promote, drift, dm-package, capture, release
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
