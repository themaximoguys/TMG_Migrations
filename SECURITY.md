# Security

- Credentials live only in GitHub Environment secrets or git-ignored local environment files.
  CI fails if any file under `environments/` other than the example is committed; gitleaks scans
  every push.
- PR dry runs are read-only by construction (`MAXIMO_PROTECTED=true`) and never receive secrets
  for pull requests from forks.
- Use least-privilege integration users: a read-only key for `dev-readonly`, separate writer keys
  per environment in Phase 2.
- Report vulnerabilities to support@themaximoguys.ai, not in public issues.
