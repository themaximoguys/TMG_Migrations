## Migration

- **ID:** MIG-
- **Ticket:**
- **Targets:** dev / test / prod

## What moves
- [ ] Configuration (`config:`)
- [ ] Migration Manager package (`dm:`)
- [ ] Data load (`data:`) — rows: ___, key: ___

## Checklist
- [ ] `python3 tools/migrate.py validate` passes locally; every `R-NN` warning is fixed or explained below
- [ ] Target environments are bootstrapped (`preflight` all `ok`)
- [ ] The **plan** comment on this PR shows the expected changes against DEV, and no FAILED rows
- [ ] `rollback:` says how to undo it on every target
- [ ] Manual steps are listed under `manual:`
- [ ] No secrets, environment files or client data beyond what this migration needs
