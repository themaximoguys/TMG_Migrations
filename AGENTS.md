# TMG Maximo Migrations — instructions for coding agents

Applies to every coding agent working here (Claude Code, Codex, Copilot, Cursor, Gemini, …).
Read `README.md`, then **`docs/RULES.md`**, then `docs/WRITING_MIGRATIONS.md`.

## Warn first
Before doing work, check the request against `docs/RULES.md`. If it would break a rule (skip an
environment, apply without a plan, load data without a key, load personal data, force-replace a
screen, touch PROD without a ticket, …) tell the user which rule (`R-NN`) and why, and ask before
continuing. Repeat any `validate` / `preflight` warnings to the user in plain words.

## Runtime
- Python 3.10+ locally; deployed Maximo scripts are Jython 2.7 — no Python 3 syntax in `src/` scripts.
- All Maximo access goes through `python3 tools/migrate.py` or `python3 -m maxdev` (vendored engine,
  REST API only) or the `tmg-maximo-dev` MCP server in `.mcp.json`. Never SQL, never curl around it.
- `maxdev/` is vendored from TMG_Max_Dev (`maxdev/ENGINE_VERSION`). Do not edit it here; change it
  upstream and refresh with `tools/sync_engine.sh`.

## Safety (never)
- Never edit `environments/.env.*` or print credentials. The user manages them; CI uses GitHub secrets.
- Never bypass `MAXIMO_PROTECTED`, never pass `--apply`/`--yes` without explicit user approval for
  that environment, never run Admin Mode or `--force-replace` without explicit approval.
- Never commit, push or open PRs unless asked.

## Order of work
1. New environment: `migrate.py bootstrap --env X` (dry run) → approval → `--apply --yes` → `preflight`.
2. New migration: copy `migrations/_TEMPLATE`, fill it, `migrate.py validate` (fix errors, explain warnings).
3. `migrate.py plan ID --env dev` → show the user the result → apply only on approval.
4. Beyond DEV, use the **promote** workflow, never a local apply: it enforces the ledger gate,
   reviewer approval and records `applied/<env>/<ID>`. `migrate.py status` / `gate` are safe to run.
   Never create, move or delete `applied/*` tags by hand.

## Validation handoff
`python3 -m unittest discover -s tests` · `python3 tools/migrate.py validate` · `python3 -m maxdev lint` ·
`git diff --check`. Report what ran, what failed, and anything not verified on a real tenant.
