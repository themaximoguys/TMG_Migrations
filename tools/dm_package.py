"""Migration Manager packages: create on the source environment, download as a verified zip.

R-17: prefer `config:` (REST). Use a DM package only for what REST cannot reach, then reference the
zip from a migration (`dm: [{zip: ./packages/<PKG>.zip}]`) so it goes through plan/apply/ledger.

    python3 tools/migrate.py dm-package create   PKGDEF [--readme TEXT] [--apply] --env dev
    python3 tools/migrate.py dm-package download PKGDEF PACKAGEID --env dev

* create   WRITES to the source environment (creates a package from the package definition).
           Without --apply it only prints what it would do. Refused on MAXIMO_PROTECTED environments.
           The raw response is saved (redacted) to .maxdev/dm/<PKGDEF>.create.json: read the package
           id there or in Maximo's Migration Manager application. NOT yet run against a real tenant
           (upstream docs/COVERAGE.md): the response shape is unverified, so the id is not parsed.
* download read-only (works with a read-only key). Saves .maxdev/dm/<PKGDEF>-<ID>.zip only if it is a
           readable zip, plus <PKGDEF>-<ID>.txt with its sha256 and entries.
"""
from __future__ import annotations

import hashlib
import json
import re
import zipfile

import migrate
from redact import redact

OUT = migrate.ROOT / ".maxdev" / "dm"
PKGDEF = re.compile(r"^[A-Za-z0-9_.-]{1,40}$")
PKGID = re.compile(r"^[0-9]{1,12}$")


def _check(pkgdef: str, package_id: str | None = None) -> None:
    if not PKGDEF.match(pkgdef or "") or pkgdef.startswith("."):
        raise ValueError(f"bad package definition name {pkgdef!r} (letters, digits, _ . - only)")
    if package_id is not None and not PKGID.match(str(package_id)):
        raise ValueError(f"bad package id {package_id!r} (digits only)")


def create(env: str, pkgdef: str, readme: str = "", apply: bool = False) -> dict:
    _check(pkgdef)
    from maxdev import admin, engine
    s = engine.Session(env)
    if not apply:
        return {"mode": "DRY-RUN", "env": env, "would": f"create a package from definition {pkgdef}"}
    s.guard_write()                                   # before any call; admin.dm_create checks again
    raw = admin.dm_create(s, pkgdef, readme)
    OUT.mkdir(parents=True, exist_ok=True)
    text = redact(json.dumps(raw, indent=2, default=str))
    (OUT / f"{pkgdef}.create.json").write_text(text + "\n", encoding="utf-8")
    return {"mode": "APPLY", "env": env, "pkgdef": pkgdef, "response": json.loads(text)}


def download(env: str, pkgdef: str, package_id: str) -> dict:
    _check(pkgdef, package_id)
    from maxdev import admin, engine
    s = engine.Session(env)
    OUT.mkdir(parents=True, exist_ok=True)
    z = OUT / f"{pkgdef}-{package_id}.zip"
    tmp = z.with_suffix(".part")
    try:
        admin.dm_download(s, pkgdef, package_id, tmp)
        if not zipfile.is_zipfile(tmp):
            head = tmp.read_bytes()[:300].decode("utf-8", "replace")
            raise ValueError(f"Maximo did not return a zip for {pkgdef}/{package_id}: {redact(head)}")
        with zipfile.ZipFile(tmp) as zf:
            bad = zf.testzip()
            entries = zf.namelist()
        if bad or not entries:
            raise ValueError(f"package zip is damaged or empty ({bad or 'no entries'})")
        tmp.replace(z)
    finally:
        tmp.unlink(missing_ok=True)
    sha = hashlib.sha256(z.read_bytes()).hexdigest()
    (OUT / f"{pkgdef}-{package_id}.txt").write_text(
        f"package definition: {pkgdef}\npackage id: {package_id}\nsource: {env}\nsha256: {sha}\n"
        f"entries ({len(entries)}):\n" + "".join(f"  {e}\n" for e in entries), encoding="utf-8")
    return {"zip": str(z.relative_to(migrate.ROOT)) if z.is_relative_to(migrate.ROOT) else str(z),
            "sha256": sha, "entries": entries}


def main(a) -> int:
    try:
        if a.action == "create":
            r = create(a.env, a.pkgdef, a.readme, a.apply)
        else:
            r = download(a.env, a.pkgdef, a.package_id)
    except (ValueError, PermissionError) as e:
        print(f"error: {redact(e)}")
        return 2
    except Exception as e:  # noqa: BLE001 — engine/HTTP error: report type + redacted text, never pass
        print(f"error: {type(e).__name__}: {redact(e)}")
        return 1
    print(json.dumps(r, indent=2))
    return 0
