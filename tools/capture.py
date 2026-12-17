"""Capture: pull configuration from DEV into src/ and start (or refresh) a migration. Read-only on Maximo.

    python3 tools/migrate.py capture MIG-0007-NEW-DOMAIN "domain:TMGPRIORITY autoscript:WO.SAVE,WO.VALIDATE"

Items are `type:NAME[,NAME…]`, separated by spaces, newlines or `;` (types as in `maxdev types`).
Each name is extracted with `maxdev extract` (GET only) into src/.
  apprights: names are GROUP/APP — the options GROUP holds on APP (authorized only) are merged into
             src/02-security/app-rights/GROUP.json; other apps already in that file are kept.
Data (optional, one object structure per run): --data-os/--data-key/--data-select/--data-where
[--data-limit] exports rows (GET only) to migrations/<ID>/data/<os>.json. `where` is required
(no unrestricted dumps), columns are explicit, the keys must be among them, more rows than the
limit fails rather than truncating. Then:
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
MAX_ROWS = migrate.MAX_ROWS                                      # R-20
GRANT_RE = re.compile(r"^[A-Z0-9_]{1,30}/[A-Z0-9_]{1,30}$")      # apprights GROUP/APP
OS_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,29}$")
ATTR_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
FILE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}\.json$")
# credentials / identities / personal data: never exported by capture (hand-write a load if truly needed)
DENY_OS_RE = re.compile(r"APIKEY|USER|PERSON|LABOR|PROP|ENDPOINT|PASSWORD|LOGIN|CRYPT|TOKEN|CERT")
# OSLC where, restricted: clauses joined by " and "; quoted values without quotes/backslashes
_VAL = r'"[A-Za-z0-9_ .%:/@+-]{0,100}"|-?[0-9]+(?:\.[0-9]+)?'
CLAUSE_RE = re.compile(rf'^([a-z][a-z0-9_.]{{0,59}})\s*(?:(=|!=|>=|<=|>|<)\s*({_VAL})|\s+in\s+\[\s*({_VAL})(\s*,\s*({_VAL}))*\s*\])$')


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
            if typ == "apprights":
                if not GRANT_RE.match(n.upper()):
                    raise ValueError(f"apprights: {n!r} must be GROUP/APP (letters, digits, _)")
                continue
            if not NAME_RE.match(n):
                raise ValueError(f"{typ}: bad name {n!r} (letters, digits, _ . - only)")
        out.append((typ, [n.upper() for n in names_l] if typ == "apprights" else names_l))
        count += len(names_l)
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


def _config_names(items) -> list[tuple[str, list[str]]]:
    """Spec/manifest names: apprights files are per group."""
    out = []
    for t, ns in items:
        if t == "apprights":
            ns = list(dict.fromkeys(n.split("/")[0] for n in ns))
        out.append((t, ns))
    return out


def check_data(d: dict | None) -> dict | None:
    if not d:
        return None
    os_name = str(d.get("os") or "").strip().upper()
    if not OS_RE.match(os_name):
        raise ValueError(f"data: bad object structure {d.get('os')!r}")
    if DENY_OS_RE.search(os_name):
        raise ValueError(f"data: {os_name} holds credentials or personal data; capture does not export it")
    key = [k.strip().lower() for k in str(d.get("key") or "").split(",") if k.strip()]
    sel = [c.strip().lower() for c in str(d.get("select") or "").split(",") if c.strip()]
    if not key:
        raise ValueError("data: key required (columns that identify a record, R-18)")
    if not sel or len(sel) > 60 or not all(ATTR_RE.match(c) for c in sel + key):
        raise ValueError("data: select must list the columns to export (letters, digits, _; no *)")
    if pii := [c for c in sel if migrate.PII_RE.search(c)]:
        raise ValueError(f"data: column(s) {pii} look like personal data; capture does not export them")
    if missing := [k for k in key if k not in sel]:
        raise ValueError(f"data: key column(s) {missing} must be in select")
    where = " ".join(str(d.get("where") or "").split())
    if not where:
        raise ValueError("data: where required — no unrestricted data dumps")
    for c in re.split(r"\s+and\s+", where):
        if not CLAUSE_RE.match(c):
            raise ValueError(f"data: where clause {c!r} not allowed (attr = \"value\", != > < >= <=, in [..], joined by and)")
    # at least one clause must really narrow: `=` or `in` with a value that is not just a wildcard
    if not any((m := CLAUSE_RE.match(c)) and (m.group(2) == "=" or m.group(4)) and
               re.sub(r'[%"\s]', "", m.group(3) or m.group(4) or "") for c in re.split(r"\s+and\s+", where)):
        raise ValueError('data: where needs at least one narrowing clause (attr = "value" or attr in [..], not just %)')
    try:
        limit = 1000 if d.get("limit") in (None, "") else int(d["limit"])
    except (TypeError, ValueError):
        raise ValueError("data: limit must be a number") from None
    if not 1 <= limit <= MAX_ROWS:
        raise ValueError(f"data: limit must be 1..{MAX_ROWS} (R-20)")
    fname = str(d.get("file") or f"{os_name.lower()}.json")
    if not FILE_RE.match(fname):
        raise ValueError(f"data: bad file name {fname!r}")
    return {"os": os_name, "key": key, "select": sel, "where": where, "limit": limit, "file": fname}


def _spec(mid: str, items, owner: str, data: dict | None = None) -> str:
    lines = [f"id: {mid}",
             'title: "TODO: one line — what moves and why"',
             'ticket: ""                      # TODO: Jira/ADO/ServiceNow (required beyond DEV, R-10)',
             f"owner: {owner}",
             "targets: [dev, test, prod]",
             "# captured from DEV by the capture workflow; add or remove items as needed",
             "config:" if items else "config: []"]
    lines += [f"  - {t}: [{', '.join(ns)}]" for t, ns in _config_names(items)]
    lines += ["dm: []"]
    if data:
        lines += ["data:", f"  - os: {data['os']}", f"    file: ./data/{data['file']}",
                  f"    key: [{', '.join(data['key'])}]", "    all_or_nothing: true"]
    else:
        lines += ["data: []"]
    lines += ["manual: []                       # TODO: steps the API cannot do",
              'rollback: "TODO: how to undo this on each target"', ""]
    return "\n".join(lines)


def _by_group(names: list[str]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for n in names:
        g, a = n.split("/")
        out.setdefault(g, [])
        if a not in out[g]:
            out[g].append(a)
    return out


def _capture_rights(s, group: str, apps: list[str]) -> str:
    """GET only: authorized sig options of GROUP per APP, merged into the group's app-rights file."""
    import json
    from maxdev import registry
    t = registry.get("apprights")
    os_name = s.os_for(t)
    hits = s.client.find(os_name, {"groupname": group})
    if not hits:
        raise CaptureError(f"security group {group} not found")
    rights = {}
    for app in apps:
        r = s.client.request("GET", f"{hits[0]['href']}/maxappsall", params={
            "lean": 1, "oslc.select": "app,sigoption{optionname,authorized}", "oslc.where": f'app="{app}"'})
        member = r.get("member") or []
        if not member:
            raise CaptureError(f"app {app} not found for group {group}")
        opts = sorted({x["optionname"] for x in member[0].get("sigoption") or [] if x.get("authorized")})
        if not opts:
            raise CaptureError(f"{group} holds no rights on {app} (grant-only deploy cannot revoke; nothing to capture)")
        rights[app] = opts
    path = t.dir / f"{group}.json"
    rec = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"groupname": group, "rights": {}}
    rec["rights"] = dict(sorted({**rec.get("rights", {}), **rights}.items()))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")
    return path.relative_to(registry.SRC.parent).as_posix()


def capture(mid: str, items_text: str, owner: str = "", env: str = "dev", data: dict | None = None) -> dict:
    if not migrate.ID_RE.match(mid or ""):
        raise ValueError(f"bad migration id {mid!r} (MIG-0001 or MIG-0001-SHORT-NAME)")
    if env != "dev":
        raise ValueError("capture reads from DEV only")
    items = parse_items(items_text)
    data = check_data(data)
    if not items and not data:
        raise ValueError("nothing to capture: give items and/or a data export")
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
        if typ == "apprights":
            for grp, apps in _by_group(names).items():
                try:
                    files.append(_capture_rights(s, grp, apps))
                except CaptureError as e:
                    missing.append(f"apprights {grp}: {e}")
            continue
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
    rows = None
    if data and not missing:
        from maxdev.store import strip_meta
        got = s.client.query(data["os"], where=data["where"], select=",".join(data["select"]),
                             max_records=data["limit"] + 1)
        if not got:
            missing.append(f"data {data['os']}: no rows match {data['where']!r} on {env}")
        elif len(got) > data["limit"]:
            missing.append(f"data {data['os']}: more than the limit of {data['limit']} rows; narrow where or raise --data-limit")
        else:
            rows = [{k: v for k, v in strip_meta(r).items() if k in data["select"]} for r in got]
    if missing:
        raise CaptureError("could not capture:\n  " + "\n  ".join(missing))
    data_out = None
    if rows is not None:
        import json
        f = spec.parent / "data" / data["file"]
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        rel = f.relative_to(migrate.MIGRATIONS.parent).as_posix()
        data_out = {"os": data["os"], "rows": len(rows), "file": rel}
        files.append(rel)

    if not exists:
        spec.parent.mkdir(parents=True, exist_ok=True)
        spec.write_text(_spec(mid, items, owner if OWNER_RE.match(owner or "") else "TODO", data), encoding="utf-8")
    m = migrate.load(mid)
    listed = _listed(m.get("config"))
    missing_in_spec = [f"{t}: {n}" for t, ns in _config_names(items) for n in ns if (t, n) not in listed]
    if data and not any(isinstance(d, dict) and str(d.get("file", "")).endswith(f"data/{data['file']}")
                        for d in m.get("data") or []):
        missing_in_spec.append(f"data: {data['os']} ./data/{data['file']}")
    errs = migrate.validate(mid)
    if errs:
        raise CaptureError(f"{mid} does not validate:\n  " + "\n  ".join(errs))
    return {"migration": mid, "env": env, "created": not exists, "items": items,
            "files": sorted(set(files)), "missing_in_spec": missing_in_spec, "data": data_out}


def markdown(r: dict) -> str:
    mid = r["migration"]
    out = [f"## Capture: {mid}", "",
           f"Extracted read-only from **{r['env']}** with `maxdev extract`. "
           + ("New migration spec written." if r["created"] else "Existing spec left as it was."), "",
           "### Files", ""]
    out += [f"- `{f}`" for f in r["files"]] or ["- (none)"]
    if r.get("data"):
        out += ["", f"Data: **{r['data']['rows']}** row(s) from `{r['data']['os']}`. Check for personal data before"
                " marking ready (RULES: no personal data beyond what the migration needs)."]
    out += ["", "### Before marking this PR ready", ""]
    if r["created"]:
        out += [f"- Fill in the `TODO`s in `migrations/{mid}/migration.yaml`: title, ticket, manual steps, rollback.",
                "- Review the extracted files: remove fields you do not mean to move."]
    if r["missing_in_spec"]:
        out += ["- Add to `config:` in the spec (captured but not listed yet):"]
        out += [f"  - `{x}`" for x in r["missing_in_spec"]]
    out += ["- **Push a commit to this branch**: a PR opened by a workflow does not start `ci`/`plan` by itself.", ""]
    return "\n".join(out)


def main(mid: str, items: str, owner: str, summary: str | None, data: dict | None = None) -> int:
    try:
        r = capture(mid, items, owner, data=data)
    except (ValueError, CaptureError) as e:
        print(f"capture: {e}")
        return 2
    md = markdown(r)
    print(md)
    if summary:
        from pathlib import Path
        Path(summary).write_text(md, encoding="utf-8")
    return 0
