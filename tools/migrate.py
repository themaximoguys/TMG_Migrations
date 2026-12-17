#!/usr/bin/env python3
"""Migration runner: one migration = migrations/<ID>/migration.yaml.

    python3 tools/migrate.py list
    python3 tools/migrate.py validate [ID ...]          offline: spec, files, data keys (CI gate)
    python3 tools/migrate.py plan  ID --env dev          read-only: ping + dry run of every step
    python3 tools/migrate.py apply ID --env dev --yes    writes (CI only after Environment approval)
    python3 tools/migrate.py preflight [ID ...] --env dev  read-only: are the object structures REST-usable?
    python3 tools/migrate.py bootstrap --env dev [--apply --yes]
                                                         once per environment: make the REST API able to
                                                         read/write every area (auth apps, TMG structures)
  ledger (offline, git tags applied/<env>/<ID> — see tools/ledger.py):
    python3 tools/migrate.py status                      which version of each migration is on dev/test/prod
    python3 tools/migrate.py gate ID --env test          apply | skip | block (promotion order, immutability)
    python3 tools/migrate.py record ID --env test        tag a successful apply (CI pushes the tag)
    python3 tools/migrate.py changed --base SHA [--env dev]   migrations whose inputs changed
    python3 tools/migrate.py fingerprint ID
    python3 tools/migrate.py capture ID "domain:X autoscript:A,B"  read-only: DEV -> src/ + migration spec
    python3 tools/migrate.py release-notes v2026.12.1             markdown for a release tag (on its checkout)

Every Maximo call goes through the vendored maxdev engine, i.e. Maximo's REST API
(/maximo/api/os/...). No database access. Order inside a migration is fixed:
    1. config  (maxdev manifest items, deployed by layer, read back and compared)
    2. dm      (Migration Manager package upload)
    3. data    (bulk loads, keyed upsert)
Manual steps are printed, never skipped silently. Exit code is non-zero on any failure.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "migrations"
ID_RE = re.compile(r"^MIG-\d{4}(-[A-Z0-9-]+)?$")
TOP_KEYS = {"id", "title", "ticket", "owner", "description", "targets", "config", "dm", "data", "manual", "rollback"}
ENVS = {"dev", "test", "prod"}

sys.path.insert(0, str(ROOT))


# ---------------------------------------------------------------- loading

def spec_path(mid: str) -> Path:
    return MIGRATIONS / mid / "migration.yaml"


def all_ids() -> list[str]:
    return sorted(p.parent.name for p in MIGRATIONS.glob("*/migration.yaml") if not p.parent.name.startswith("_"))


def load(mid: str) -> dict:
    p = spec_path(mid)
    if not p.is_file():
        raise SystemExit(f"{mid}: no {p.relative_to(ROOT)}")
    return yaml.safe_load(p.read_text(encoding="utf-8")) or {}


def _rel(p: Path) -> str:
    try:
        return str(p.resolve().relative_to(ROOT))
    except ValueError:
        return str(p)


def _resolve(mid: str, f: str) -> Path:
    """Paths in a spec are relative to the repo root, or to the migration folder with ./"""
    return (MIGRATIONS / mid / f[2:]) if f.startswith("./") else (ROOT / f)


# ---------------------------------------------------------------- validate (offline)

def validate(mid: str) -> list[str]:
    errs: list[str] = []
    try:
        m = load(mid)
    except (SystemExit, yaml.YAMLError) as e:
        return [str(e)]
    if not ID_RE.match(mid):
        errs.append(f"folder name {mid!r} must look like MIG-0001 or MIG-0001-SHORT-NAME")
    if m.get("id") != mid:
        errs.append(f"id {m.get('id')!r} must equal folder name {mid!r}")
    for k in ("title", "owner", "rollback"):
        if not str(m.get(k) or "").strip():
            errs.append(f"{k}: required")
    unknown = set(m) - TOP_KEYS
    if unknown:
        errs.append(f"unknown keys: {sorted(unknown)}")
    targets = m.get("targets") or []
    if not targets or not set(targets) <= ENVS:
        errs.append(f"targets: list from {sorted(ENVS)} required, got {targets!r}")
    if not (m.get("config") or m.get("data") or m.get("dm")):
        errs.append("nothing to migrate: give config, data or dm")

    # config: resolve through maxdev's own manifest resolver so CI fails on what deploy would fail on
    if m.get("config"):
        try:
            from maxdev import manifest
            resolved = manifest.items({"items": m["config"]})
            if not resolved:
                errs.append("config: resolves to no files")
        except Exception as e:  # noqa: BLE001 — report any resolver error as a validation error
            errs.append(f"config: {e}")

    for i, d in enumerate(m.get("dm") or []):
        z = d.get("zip") if isinstance(d, dict) else None
        if not z:
            errs.append(f"dm[{i}]: zip required")
        elif not _resolve(mid, z).is_file():
            errs.append(f"dm[{i}]: {z} not found")

    from maxdev import data as mxdata
    for i, d in enumerate(m.get("data") or []):
        tag = f"data[{i}]"
        if not isinstance(d, dict) or not d.get("os") or not d.get("file"):
            errs.append(f"{tag}: os and file required"); continue
        key = d.get("key") or []
        if not key:
            errs.append(f"{tag}: key required (upsert match columns) — loads without a key create duplicates")
        f = _resolve(mid, d["file"])
        if not f.is_file():
            errs.append(f"{tag}: {d['file']} not found"); continue
        try:
            rows = mxdata.read_rows(f)
        except Exception as e:  # noqa: BLE001
            errs.append(f"{tag}: unreadable {d['file']}: {e}"); continue
        if not rows:
            errs.append(f"{tag}: {d['file']} has no rows")
        seen = set()
        for n, r in enumerate(rows, 1):
            missing = [k for k in key if not str(r.get(k, "")).strip()]
            if missing:
                errs.append(f"{tag}: row {n} missing key {missing}"); break
            kv = tuple(str(r[k]) for k in key)
            if kv in seen:
                errs.append(f"{tag}: duplicate key {dict(zip(key, kv))} at row {n}"); break
            seen.add(kv)
    return errs


# ---------------------------------------------------------------- rule warnings (docs/RULES.md)

SITE_LEVEL_OS = {"MXAPIASSET", "MXAPILOCATION", "MXAPIOPERLOC", "MXAPIWO", "MXAPIWODETAIL",
                 "MXAPIINVENTORY", "MXAPIINVBAL", "MXAPIPM", "MXAPIASSETMETER", "MXAPILOCMETER"}
PII_RE = re.compile(r"(e-?mail|phone|mobile|birth|dob|ssn|social|passport|home_?addr|salary)", re.I)
MAX_ROWS, MAX_CONFIG_FILES = 5000, 40


def warnings(mid: str) -> list[str]:
    """Non-blocking rule checks; each message starts with the rule id in docs/RULES.md."""
    out: list[str] = []
    try:
        m = load(mid)
    except (SystemExit, yaml.YAMLError):
        return out
    targets = set(m.get("targets") or [])
    if targets & {"test", "prod"} and not str(m.get("ticket") or "").strip():
        out.append("R-10: targets include test/prod but ticket is empty")
    manual = " ".join(str(x) for x in (m.get("manual") or [])).lower()
    config = m.get("config") or []
    kinds = {k for entry in config if isinstance(entry, dict) for k in entry}
    if config:
        try:
            from maxdev import manifest
            n = len(manifest.items({"items": config}))
            if n > MAX_CONFIG_FILES:
                out.append(f"R-07: {n} config files — split into smaller migrations that can be rolled back")
            kinds |= {t.id for t, _ in manifest.items({"items": config})}
        except Exception:  # noqa: BLE001 — validate() already reports resolver errors
            pass
    if "object" in kinds and "configuration" not in manual:
        out.append("R-12: config changes an object; add 'Apply Configuration Changes' (and any Admin Mode window) to manual")
    if "appxml" in kinds:
        out.append("R-14: App Designer screen in config — review the screen diff in the plan; never --force-replace without approval")
    if m.get("dm"):
        out.append("R-17: Migration Manager package used — confirm REST config cannot carry these records")
    from maxdev import data as mxdata
    for i, d in enumerate(m.get("data") or []):
        if not isinstance(d, dict) or not d.get("file"):
            continue
        tag = f"data[{i}] {d.get('os', '')}"
        if d.get("all_or_nothing") is False:
            out.append(f"R-19: {tag}: all_or_nothing is false — a failure leaves a half-loaded batch")
        if str(d.get("os", "")).upper() in SITE_LEVEL_OS and "siteid" not in [k.lower() for k in d.get("key") or []]:
            out.append(f"R-22: {tag}: site-level object without siteid in key")
        try:
            rows = mxdata.read_rows(_resolve(mid, d["file"]))
        except Exception:  # noqa: BLE001
            continue
        if len(rows) > MAX_ROWS:
            out.append(f"R-20: {tag}: {len(rows)} rows in one file (> {MAX_ROWS}) — split by site or batch")
        cols = sorted({c for r in rows[:200] for c in r if PII_RE.search(c)})
        if cols:
            out.append(f"R-21: {tag}: columns look personal {cols} — load only if required and say why in the PR")
    return out


# ---------------------------------------------------------------- plan / apply (tenant)

def _maxdev(args: list[str], env: str) -> tuple[int, str]:
    """Runs the vendored maxdev CLI in-process (same code path as `python3 -m maxdev`)."""
    from maxdev import cli
    print(f"$ maxdev --env {env} {' '.join(args)}", flush=True)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            rc = cli.main(["--env", env, *args])
        except SystemExit as e:  # argparse errors
            rc = e.code if isinstance(e.code, int) else 1
        except Exception as e:  # noqa: BLE001 — any engine error fails the step, never passes silently
            print(f"error: {type(e).__name__}: {e}")
            rc = 1
    out = buf.getvalue()
    print(out.rstrip(), flush=True)
    return int(rc or 0), out


def run(mid: str, env: str, apply: bool) -> int:
    errs = validate(mid)
    if errs:
        print(f"{mid}: invalid — fix before contacting Maximo:\n  " + "\n  ".join(errs))
        return 2
    m = load(mid)
    if env not in (m.get("targets") or []):
        print(f"{mid}: {env} is not in targets {m.get('targets')}"); return 2
    mode = "APPLY" if apply else "PLAN"
    print(f"=== {mode} {mid} — {m['title']}  ->  {env}")
    report = {"migration": mid, "env": env, "mode": mode, "steps": []}

    def step(name, args):
        rc, out = _maxdev(args, env)
        report["steps"].append({"step": name, "rc": rc})
        return rc

    if step("ping", ["ping"]):
        print("cannot reach Maximo — stopping"); _write(report); return 1

    rows = preflight(m, env)
    report["preflight"] = rows
    _print_preflight(rows)
    if any(r["status"] != "ok" for r in rows):
        print(f"{env} is not ready for {mid} — run: python3 tools/migrate.py bootstrap --env {env}"
              " (or set the auth app on the data structure listed above)")
        report["result"] = "NOT-READY"; _write(report); return 1

    flag = ["--apply"] if apply else []
    failed = 0
    if m.get("config"):
        tmp = ROOT / ".maxdev" / f"{mid}.manifest.yaml"
        tmp.parent.mkdir(exist_ok=True)
        tmp.write_text(yaml.safe_dump({"name": mid, "items": m["config"], "manual": m.get("manual") or []}), encoding="utf-8")
        if not apply:
            failed |= bool(step("config-diff", ["diff", "--manifest", str(tmp)]))
        failed |= bool(step("config-deploy", ["deploy", "--manifest", str(tmp), *flag]))
    if not failed:
        for d in m.get("dm") or []:
            if step(f"dm-upload {d['zip']}", ["dm", "upload", str(_resolve(mid, d["zip"])), *flag]):
                failed = 1; break
    if not failed:
        for d in m.get("data") or []:
            args = ["data", "load", d["os"], str(_resolve(mid, d["file"])), "--key", ",".join(d["key"]), *flag]
            if d.get("all_or_nothing", True):
                args.append("--all-or-nothing")
            rc, out = _maxdev(args, env)
            bad = rc != 0 or bool(re.search(r'"failed":\s*[1-9]', out))
            report["steps"].append({"step": f"data {d['os']}", "rc": 1 if bad else 0})
            if bad:
                failed = 1; break

    if m.get("manual"):
        print("\nMANUAL STEPS (not automatable through the API — do them and record evidence):")
        for s in m["manual"]:
            print(f"  - {s}")
    report["result"] = "FAILED" if failed else "OK"
    _write(report)
    print(f"=== {mode} {mid} -> {env}: {report['result']}")
    return 1 if failed else 0


# ---------------------------------------------------------------- preflight / bootstrap (tenant)

def preflight(m: dict, env: str) -> list[dict]:
    """Read-only: every object structure this migration needs must answer a REST GET.
    'unauthorized' = no auth app or no rights (BMXAA9301E); 'missing'/'unusable' = bootstrap needed."""
    from maxdev import engine, manifest
    rows: list[dict] = []
    try:
        s = engine.Session(env)
    except Exception as e:  # noqa: BLE001
        return [{"need": "session", "os": "-", "status": f"error: {e}"}]

    def probe(name):
        try:
            return s.client.os_probe(name)
        except Exception as e:  # noqa: BLE001
            return f"error: {type(e).__name__}"

    if m.get("config"):
        types = []
        for t, _f in manifest.items({"items": m["config"]}):
            if t not in types:
                types.append(t)
        for t in types:
            override = s.vals.get(f"MAXIMO_OS_{t.id.upper()}")
            candidates = [override] if override else list(t.os or [])
            if not candidates:
                rows.append({"need": f"config {t.id}", "os": f"handler:{t.handler}", "status": "ok"})
                continue
            probes = {o: probe(o) for o in candidates}
            ok = [o for o, v in probes.items() if v == "ok"]
            rows.append({"need": f"config {t.id}", "os": ok[0] if ok else " | ".join(f"{o}:{v}" for o, v in probes.items()),
                         "status": "ok" if ok else "NOT-READY"})
    for d in m.get("data") or []:
        v = probe(d["os"])
        rows.append({"need": "data", "os": d["os"] if v == "ok" else f"{d['os']}:{v}",
                     "status": "ok" if v == "ok" else "NOT-READY"})
    return rows


def _print_preflight(rows: list[dict]) -> None:
    print("preflight (object structures over REST):")
    for r in rows:
        print(f"  [{r['status']:<9}] {r['need']:<24} {r['os']}")


def bootstrap(env: str, apply: bool) -> int:
    """Same sequence as TMG_Max_Dev src/00_predeployment/README.md, as one command."""
    mode = "APPLY" if apply else "PLAN"
    report = {"migration": "BOOTSTRAP", "env": env, "mode": mode, "steps": []}
    flag = ["--apply"] if apply else []
    print(f"=== BOOTSTRAP {mode} -> {env}")
    for name, args in (("ping", ["ping"]),
                       ("authapps", ["bootstrap", "authapps", *flag]),   # auth app on IBM MX* structures (no copies)
                       ("predeployment", ["bootstrap", *flag]),          # TMG* structures + TMG_EXPORT_PRES
                       ("doctor", ["doctor"])):                          # every area: ok | NO-AUTH | MISSING
        rc, out = _maxdev(args, env)
        report["steps"].append({"step": name, "rc": rc})
        if rc:
            report["result"] = "FAILED"; _write(report)
            print(f"=== BOOTSTRAP {mode} -> {env}: FAILED at {name}")
            return 1
        if name == "predeployment" and re.search(r"FAILED", out):
            report["result"] = "FAILED"; _write(report); return 1
    report["result"] = "OK"
    _write(report)
    print(f"=== BOOTSTRAP {mode} -> {env}: OK" + ("" if apply else "  (dry run — re-run with --apply --yes)"))
    return 0


def _write(report: dict) -> None:
    out = ROOT / ".maxdev" / "reports"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{report['migration']}.{report['env']}.{report['mode'].lower()}.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- cli

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    v = sub.add_parser("validate"); v.add_argument("ids", nargs="*")
    v.add_argument("--strict", action="store_true", help="rule warnings fail too (use for PROD-bound migrations)")
    for name in ("plan", "apply"):
        x = sub.add_parser(name); x.add_argument("id"); x.add_argument("--env", required=True, choices=sorted(ENVS))
        if name == "apply":
            x.add_argument("--yes", action="store_true", help="required: confirms a live write")
    x = sub.add_parser("preflight"); x.add_argument("ids", nargs="*"); x.add_argument("--env", required=True, choices=sorted(ENVS))
    x = sub.add_parser("bootstrap"); x.add_argument("--env", required=True, choices=sorted(ENVS))
    x.add_argument("--apply", action="store_true"); x.add_argument("--yes", action="store_true")
    sub.add_parser("status")
    for name in ("gate", "record"):
        x = sub.add_parser(name); x.add_argument("id"); x.add_argument("--env", required=True, choices=sorted(ENVS))
    x = sub.add_parser("changed"); x.add_argument("--base", required=True); x.add_argument("--head", default="HEAD")
    x.add_argument("--env", choices=sorted(ENVS), help="only migrations that target this environment")
    x = sub.add_parser("fingerprint"); x.add_argument("id")
    x = sub.add_parser("drift", help="read-only: live config vs the version the ledger recorded (exit 0 clean, 1 drift, 2 error)")
    x.add_argument("--env", required=True, choices=sorted(ENVS))
    x = sub.add_parser("dm-package", help="Migration Manager: create (writes, needs --apply) or download (read-only) a package")
    x.add_argument("action", choices=["create", "download"]); x.add_argument("pkgdef")
    x.add_argument("package_id", nargs="?", help="download: package id (digits)")
    x.add_argument("--readme", default=""); x.add_argument("--apply", action="store_true")
    x.add_argument("--env", required=True, choices=sorted(ENVS))
    x = sub.add_parser("capture", help="read-only: extract items from DEV into src/ and start/refresh a migration spec")
    x.add_argument("id"); x.add_argument("items", nargs="?", default="", help='e.g. "domain:TMGPRIORITY autoscript:WO.SAVE apprights:GROUP/WOTRACK"')
    x.add_argument("--owner", default=""); x.add_argument("--summary", help="also write the markdown summary here")
    for f in ("os", "key", "select", "where", "limit", "file"):
        x.add_argument(f"--data-{f}", default="", help={"os": "data export: object structure, e.g. MXAPILOCATION",
                       "key": "match columns, e.g. location,siteid", "select": "columns to export (must include key)",
                       "where": 'required, e.g. siteid="BEDFORD" and type="STOREROOM"',
                       "limit": "max rows (default 1000)", "file": "file name under data/ (default <os>.json)"}[f])
    x = sub.add_parser("release-notes", help="offline: markdown notes for a v… tag (run on a checkout of that tag)")
    x.add_argument("tag"); x.add_argument("--prev", help="previous release tag (default: newest v… before TAG)")
    x.add_argument("--out", help="write to this file instead of stdout")
    a = ap.parse_args(argv)

    if a.cmd == "capture":
        import capture
        data = {f: getattr(a, f"data_{f}") for f in ("os", "key", "select", "where", "limit", "file")}
        return capture.main(a.id, a.items, a.owner, a.summary, data if a.data_os else None)
    if a.cmd == "release-notes":
        import release
        return release.main(a.tag, a.prev, a.out)

    if a.cmd == "dm-package":
        import dm_package
        if a.action == "download" and not a.package_id:
            print("dm-package download needs PACKAGE_ID"); return 2
        return dm_package.main(a)
    if a.cmd == "drift":
        import drift
        return drift.main(a.env)

    if a.cmd in ("status", "gate", "record", "changed", "fingerprint"):
        return _ledger_cmd(a)

    if a.cmd == "list":
        for mid in all_ids():
            m = load(mid)
            print(f"{mid:<28}{','.join(m.get('targets') or []):<16}{m.get('title', '')}")
        return 0
    if a.cmd == "validate":
        ids = a.ids or all_ids()
        bad = 0
        nwarn = 0
        gha = bool(os.environ.get("GITHUB_ACTIONS"))
        for mid in ids:
            errs = validate(mid)
            warns = warnings(mid)
            fail = bool(errs) or (a.strict and bool(warns))
            print(f"[{'FAIL' if fail else ' OK '}] {mid}")
            for e in errs:
                print(f"       error: {e}")
            for w in warns:
                print(f"       warn:  {w}   (docs/RULES.md)")
                if gha:
                    print(f"::warning file=migrations/{mid}/migration.yaml::{w}")
            bad += fail
            nwarn += len(warns)
        print(f"{len(ids)} migration(s), {bad} failed, {nwarn} rule warning(s)")
        return 1 if bad else 0
    if a.cmd == "plan":
        return run(a.id, a.env, apply=False)
    if a.cmd == "preflight":
        ids = a.ids or [i for i in all_ids() if a.env in (load(i).get("targets") or [])]
        bad = 0
        for mid in ids:
            print(f"--- {mid}")
            rows = preflight(load(mid), a.env)
            _print_preflight(rows)
            bad += any(r["status"] != "ok" for r in rows)
        print(f"{len(ids)} migration(s), {bad} not ready on {a.env}" + (f" — run: python3 tools/migrate.py bootstrap --env {a.env}" if bad else ""))
        return 1 if bad else 0
    if a.cmd == "bootstrap":
        if a.apply and not a.yes:
            print("bootstrap --apply writes object structures and a script to Maximo: pass --yes as well")
            return 2
        return bootstrap(a.env, apply=a.apply)
    if not a.yes:
        print("apply writes to Maximo: pass --yes (CI passes it only after GitHub Environment approval)")
        return 2
    return run(a.id, a.env, apply=True)


def _ledger_cmd(a) -> int:
    import ledger
    if a.cmd == "fingerprint":
        print(ledger.fingerprint(a.id)); return 0
    if a.cmd == "status":
        print(f"{'migration':<28}" + "".join(f"{e:<10}" for e in ledger.ORDER))
        for r in ledger.status():
            print(f"{r['migration']:<28}" + "".join(f"{r[e]:<10}" for e in ledger.ORDER))
        return 0
    if a.cmd == "changed":
        ids = ledger.changed(a.base, a.head)
        if a.env:
            ids = [i for i in ids if a.env in (load(i).get("targets") or [])]
        print(" ".join(ids)); return 0
    if a.cmd == "record":
        print(ledger.record(a.id, a.env)); return 0
    g = ledger.gate(a.id, a.env)
    print(f"{g['decision'].upper()}: {a.id} -> {a.env}: {g['reason']}  (fingerprint {g['fingerprint'][:12]})")
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(f"decision={g['decision']}\nfingerprint={g['fingerprint']}\n")
    return 1 if g["decision"] == "block" else 0


if __name__ == "__main__":
    sys.exit(main())
