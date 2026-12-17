"""Capture: pull configuration from DEV into src/ and start (or refresh) a migration. Read-only on Maximo.

    python3 tools/migrate.py capture MIG-0007-NEW-DOMAIN "domain:TMGPRIORITY autoscript:WO.SAVE,WO.VALIDATE"

Items are `type:NAME[,NAME…]`, separated by spaces, newlines or `;` (types as in `maxdev types`).
Each name is extracted with `maxdev extract` (GET only) into src/. Then:
  * new migration  -> migrations/<ID>/migration.yaml is written with these items as `config:` and TODOs
                      for title, ticket and rollback (the author completes them in the PR);
  * existing one   -> the spec is never rewritten (hand-written comments/fields survive); items it
                      does not list yet are reported so the author adds them.
Refused for a migration already applied to TEST or PROD (R-08: add a new migration instead).
Source is DEV only (DEV-only decision). The capture workflow commits the result to branch
migration/<ID> and opens a draft PR.
"""
from __future__ import annotations

import re

import ledger
import migrate

NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")    # no quotes/spaces: names go into oslc.where
OWNER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}$")
MAX_ITEMS = 40                                                   # R-07: one business change


class CaptureError(Exception):
    pass


def parse_items(text: str) -> list[tuple[str, list[str]]]:
    from maxdev import registry
    out, count = [], 0
    for tok in re.split(r"[\s;]+", text or ""):
        if not tok:
            continue
        typ, sep, names = tok.partition(":")
        if not sep or typ not in registry.types():
            raise ValueError(f"{tok!r}: expected type:NAME[,NAME] with a type from `maxdev types`")
        names_l = [n for n in names.split(",") if n]
        if not names_l:
            raise ValueError(f"{tok!r}: no names")
        for n in names_l:
            if not NAME_RE.match(n):
                raise ValueError(f"{typ}: bad name {n!r} (letters, digits, _ . - only)")
        out.append((typ, names_l))
        count += len(names_l)
    if not out:
        raise ValueError("no items given")
    if count > MAX_ITEMS:
        raise ValueError(f"{count} items: more than {MAX_ITEMS} is not one business change (R-07); split it")
    return out


def _listed(config) -> set[tuple[str, str]]:
    got = set()
    for entry in config or []:
        for k, v in (entry or {}).items():
            for n in (v if isinstance(v, list) else [v]):
                got.add((k, str(n)))
    return got


def _spec(mid: str, items, owner: str) -> str:
    lines = [f"id: {mid}",
             'title: "TODO: one line — what moves and why"',
             'ticket: ""                      # TODO: Jira/ADO/ServiceNow (required beyond DEV, R-10)',
             f"owner: {owner}",
             "targets: [dev, test, prod]",
             "# captured from DEV by the capture workflow; add or remove items as needed",
             "config:"]
    lines += [f"  - {t}: [{', '.join(ns)}]" for t, ns in items]
    lines += ["dm: []", "data: []", "manual: []                       # TODO: steps the API cannot do",
              'rollback: "TODO: how to undo this on each target"', ""]
    return "\n".join(lines)


def capture(mid: str, items_text: str, owner: str = "", env: str = "dev") -> dict:
    if not migrate.ID_RE.match(mid or ""):
        raise ValueError(f"bad migration id {mid!r} (MIG-0001 or MIG-0001-SHORT-NAME)")
    if env != "dev":
        raise ValueError("capture reads from DEV only")
    items = parse_items(items_text)
    spec = migrate.spec_path(mid)
    exists = spec.exists()
    if exists:
        for e in ("test", "prod"):
            if ledger.record_of(mid, e):
                raise CaptureError(f"R-08: {mid} is already applied to {e}; capture into a NEW migration")

    from maxdev import engine
    s = engine.Session(env)
    files, missing = [], []
    for typ, names in items:
        for n in names:
            try:
                r = engine.extract(s, typ, [n])
            except Exception as e:  # noqa: BLE001 — report per item, keep going
                missing.append(f"{typ} {n}: {type(e).__name__}: {e}")
                continue
            if r.get("skipped") and not r.get("files"):
                missing.append(f"{typ} {n}: {r['skipped']}")
            elif not r.get("records"):
                missing.append(f"{typ} {n}: not found on {env}")
            files += r.get("files") or []
    if missing:
        raise CaptureError("could not capture:\n  " + "\n  ".join(missing))

    if not exists:
        spec.parent.mkdir(parents=True, exist_ok=True)
        spec.write_text(_spec(mid, items, owner if OWNER_RE.match(owner or "") else "TODO"), encoding="utf-8")
    listed = _listed(migrate.load(mid).get("config"))
    missing_in_spec = [f"{t}: {n}" for t, ns in items for n in ns if (t, n) not in listed]
    errs = migrate.validate(mid)
    if errs:
        raise CaptureError(f"{mid} does not validate:\n  " + "\n  ".join(errs))
    return {"migration": mid, "env": env, "created": not exists, "items": items,
            "files": sorted(set(files)), "missing_in_spec": missing_in_spec}


def markdown(r: dict) -> str:
    mid = r["migration"]
    out = [f"## Capture: {mid}", "",
           f"Extracted read-only from **{r['env']}** with `maxdev extract`. "
           + ("New migration spec written." if r["created"] else "Existing spec left as it was."), "",
           "### Files", ""]
    out += [f"- `{f}`" for f in r["files"]] or ["- (none)"]
    out += ["", "### Before marking this PR ready", ""]
    if r["created"]:
        out += [f"- Fill in the `TODO`s in `migrations/{mid}/migration.yaml`: title, ticket, manual steps, rollback.",
                "- Review the extracted files: remove fields you do not mean to move."]
    if r["missing_in_spec"]:
        out += ["- Add to `config:` in the spec (captured but not listed yet):"]
        out += [f"  - `{x}`" for x in r["missing_in_spec"]]
    out += ["- **Push a commit to this branch**: a PR opened by a workflow does not start `ci`/`plan` by itself.", ""]
    return "\n".join(out)


def main(mid: str, items: str, owner: str, summary: str | None) -> int:
    try:
        r = capture(mid, items, owner)
    except (ValueError, CaptureError) as e:
        print(f"capture: {e}")
        return 2
    md = markdown(r)
    print(md)
    if summary:
        from pathlib import Path
        Path(summary).write_text(md, encoding="utf-8")
    return 0
