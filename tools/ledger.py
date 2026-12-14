"""Migration ledger and promotion gate. Offline: needs git, never Maximo.

Each successful apply is recorded as an annotated git tag

    applied/<env>/<MIGRATION-ID>       message = JSON {migration, env, fingerprint, commit, run, at}

so the record lives in Git (auditable, no commits to main) and CI pushes it with the
workflow token. The fingerprint is a sha256 over every input of a migration: the spec,
its data files, DM zips and every config file the spec resolves to. Promotion rules:

  * the target must be listed in the migration's `targets`;
  * the previous target (dev -> test -> prod order) must have applied the SAME fingerprint,
    so what reaches PROD is byte-for-byte what was applied before it;
  * test/prod are immutable: an applied migration with a different fingerprint is refused
    (R-08 — add a new migration); the same fingerprint is skipped as already applied;
  * dev is mutable: a changed migration is re-applied there.

Trust: these rules read tags from the repository. They stop mistakes, not a person who can
push tags — that is the job of the GitHub tag rulesets (`applied/**` writable only by GitHub
Actions, `v*` maintainers only) and environment deployment rules. See docs/CI.md.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import subprocess
from pathlib import Path

import migrate

ORDER = ["dev", "test", "prod"]
REPO: Path = migrate.ROOT          # git work tree (tests point this at a temp repo)
TAG = "applied/{env}/{mid}"


# ---------------------------------------------------------------- fingerprint

def inputs(mid: str) -> list[Path]:
    """Every file whose content decides what the migration does."""
    m = migrate.load(mid)
    files = {migrate.spec_path(mid).resolve()}
    if m.get("config"):
        from maxdev import manifest
        files |= {f.resolve() for _t, f in manifest.items({"items": m["config"]})}
    for d in m.get("data") or []:
        files.add(migrate._resolve(mid, d["file"]).resolve())
    for d in m.get("dm") or []:
        files.add(migrate._resolve(mid, d["zip"]).resolve())
    return sorted(files)


def _relrepo(p: Path) -> str:
    try:
        return p.resolve().relative_to(REPO.resolve()).as_posix()
    except ValueError:
        return p.as_posix()


def fingerprint(mid: str) -> str:
    h = hashlib.sha256()
    for f in inputs(mid):
        h.update(_relrepo(f).encode() + b"\0")
        h.update(f.read_bytes().replace(b"\r\n", b"\n"))   # line endings never change a fingerprint
        h.update(b"\0")
    return h.hexdigest()


# ---------------------------------------------------------------- git

def _git(*args: str, check: bool = True) -> str:
    r = subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True)
    if check and r.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout


def record_of(mid: str, env: str) -> dict | None:
    name = TAG.format(env=env, mid=mid)
    if not _git("tag", "-l", name).strip():
        return None
    body = _git("tag", "-l", "--format=%(contents)", name).strip()
    try:
        return json.loads(body.split("\n-----BEGIN")[0])
    except json.JSONDecodeError:
        return {"migration": mid, "env": env, "fingerprint": None, "unreadable": body[:200]}


def record(mid: str, env: str) -> str:
    """Create the annotated tag for a successful apply. CI pushes it afterwards."""
    data = {"migration": mid, "env": env, "fingerprint": fingerprint(mid),
            "commit": _git("rev-parse", "HEAD").strip(),
            "run": os.environ.get("GITHUB_SERVER_URL", "") and
                   f"{os.environ['GITHUB_SERVER_URL']}/{os.environ.get('GITHUB_REPOSITORY')}/actions/runs/{os.environ.get('GITHUB_RUN_ID')}",
            "at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    name = TAG.format(env=env, mid=mid)
    # dev is mutable: move its tag; test/prod tags are never moved (gate refuses earlier)
    force = ["-f"] if env == "dev" else []
    _git("tag", *force, "-a", name, "-m", json.dumps(data, indent=2))
    return name


# ---------------------------------------------------------------- gate

def gate(mid: str, env: str) -> dict:
    """-> {decision: apply|skip|block, reason, fingerprint}"""
    m = migrate.load(mid)
    targets = [e for e in ORDER if e in (m.get("targets") or [])]
    fp = fingerprint(mid)
    out = {"migration": mid, "env": env, "fingerprint": fp}
    if env not in targets:
        return {**out, "decision": "block", "reason": f"{env} is not in targets {targets}"}
    prev = targets[targets.index(env) - 1] if targets.index(env) > 0 else None
    if prev:
        pr = record_of(mid, prev)
        if not pr:
            return {**out, "decision": "block", "reason": f"R-05: not applied to {prev} yet — promote in order {' -> '.join(targets)}"}
        if pr.get("fingerprint") != fp:
            return {**out, "decision": "block",
                    "reason": f"R-05: {prev} applied a different version ({str(pr.get('fingerprint'))[:12]}) "
                              f"than this commit ({fp[:12]}) — apply this version to {prev} first"}
    cur = record_of(mid, env)
    if cur:
        if cur.get("fingerprint") == fp:
            return {**out, "decision": "skip", "reason": f"already applied to {env} at {cur.get('at')}"}
        if env != "dev":
            return {**out, "decision": "block",
                    "reason": f"R-08: {mid} was applied to {env} with a different version — add a new migration instead of editing it"}
        return {**out, "decision": "apply", "reason": "changed since last dev apply"}
    return {**out, "decision": "apply", "reason": "not applied yet"}


def changed(base: str, head: str = "HEAD") -> list[str]:
    """Migrations whose fingerprint inputs changed between two commits."""
    names = {n for n in _git("diff", "--name-only", f"{base}...{head}").splitlines() if n}
    out = []
    for mid in migrate.all_ids():
        try:
            if names & {_relrepo(f) for f in inputs(mid)}:
                out.append(mid)
        except Exception:  # noqa: BLE001 — an invalid spec is reported by validate, not here
            if any(n.startswith(f"migrations/{mid}/") for n in names):
                out.append(mid)
    return out


def status() -> list[dict]:
    rows = []
    for mid in migrate.all_ids():
        fp = fingerprint(mid)
        row = {"migration": mid}
        for env in ORDER:
            r = record_of(mid, env)
            row[env] = "-" if not r else ("current" if r.get("fingerprint") == fp else "OUTDATED")
        rows.append(row)
    return rows
