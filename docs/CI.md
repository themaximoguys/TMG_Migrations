# CI/CD setup

## Workflows

| File | Trigger | Secrets | Purpose |
|---|---|---|---|
| `ci.yml` | push to `main`, every PR | none | tests, validate, lint, actionlint, gitleaks |
| `bootstrap.yml` | manual (target, apply) | `<target>-readonly`, then `<target>` | doctor + dry run; apply after approval |
| `deploy-dev.yml` | push to `main` (migrations/src), manual | `dev` | gate → plan → apply → tag, per changed migration |
| `promote.yml` | manual (migration, target) | `<target>-readonly`, then `<target>` | gate → plan → approval → apply → tag |
| `plan.yml` | PR touching `migrations/**` or `src/**`, manual | `dev-readonly` environment | read-only dry run vs DEV, PR comment |

`plan.yml` uses `pull_request` (not `pull_request_target`), so forks never get secrets, and it forces
`MAXIMO_PROTECTED=true`, so the engine refuses any write even if a command asked for one.

## One-time GitHub setup

1. **Environment `dev-readonly`** (Settings → Environments):
   - Secrets: `MAXIMO_BASE_URL` (…/maximo), `MAXIMO_API_KEY` (API key of a *read-only* integration
     user), `MAXDEV_LICENSE` (licence key text).
   - Variable (optional): `MAXIMO_VERIFY_TLS=false` only for lab clusters with self-signed certs.
   For bootstrap, also create `test-readonly` / `prod-readonly` (read-only keys) and `dev` / `test` /
   `prod` (writer keys, **required reviewers**; prod: 2 reviewers, deployment branch `main` only).
2. **Branch protection on `main`**: require PRs, 1+ approval, CODEOWNERS review, and status checks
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
| `test-readonly`, `prod-readonly` | read-only API key | deployment branch `main` + tags `v*` (prod-readonly: tags `v*` only) |
| `dev` | writer API key | deployment branch `main` only; reviewers optional |
| `test` | writer API key | **required reviewers (1+)**, deployment branch `main` + tags `v*` |
| `prod` | writer API key | **required reviewers (2)**, prevent self-review, deployment **tags `v*` only**, wait timer (e.g. 10 min) |

Each environment needs `MAXIMO_BASE_URL`, `MAXIMO_API_KEY`, `MAXDEV_LICENSE`. Use a different
integration user per environment; never reuse a PROD key elsewhere.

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
   `applied/dev/<ID>` tag would let a migration skip DEV.
4. **Branch ruleset `main`**: PRs + reviews + required checks, no force push (see step 2 above).

`applied/dev/*` tags move when a migration is re-applied to DEV (Actions only, via the bypass).

**Releasing to PROD:** after TEST is signed off, create a release tag (`git tag v2026.12.1 && git push
origin v2026.12.1`), then run **promote** with *Use workflow from → Tags → v2026.12.1* and target `prod`.

## Local parity

`git config core.hooksPath .githooks` runs the same offline gate before every push.
