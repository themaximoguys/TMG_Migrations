"""Configuration drift: does the live environment still match what the ledger says was applied?

Read-only. For every migration recorded on <env> (tag applied/<env>/<ID>):
  * not-applied  no record on this environment: nothing to compare
  * pending      the repo's version differs from the recorded one (deploy/promote not done yet):
                 a diff would only show the unpromoted change, so it is listed, not compared
  * in-sync      the recorded version is current and every config file matches live
  * drift        a config file differs from live, or is missing there (someone changed Maximo
                 outside a migration)
  * error        a file could not be compared (the environment is not "clean" then)

Only `config:` is compared. `data:` loads are not: users change those records in Maximo as normal
work, so a difference there is not drift. `dm:` packages have no live read-back.

    python3 tools/migrate.py drift --env test      exit 0 clean, 1 drift, 2 error
Writes .maxdev/reports/drift.<env>.json and drift.<env>.md (the markdown is the issue body in CI).
"""
from __future__ import annotations

import datetime as dt
import json

import ledger
import migrate

REPORTS = migrate.ROOT / ".maxdev" / "reports"
DIFF_LINES = 60                     # per file in the markdown; the JSON keeps the engine's full diff


def check(env: str) -> dict:
    from maxdev import engine, manifest
    report = {"env": env, "at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
              "status": "clean", "migrations": [], "error": None}
    todo = []
    for mid in migrate.all_ids():
        m = migrate.load(mid)
        if not m.get("config") or env not in (m.get("targets") or []):
            continue
        rec = ledger.record_of(mid, env)
        if not rec:
            report["migrations"].append({"migration": mid, "state": "not-applied", "files": []})
        elif rec.get("fingerprint") != ledger.fingerprint(mid):
            report["migrations"].append({"migration": mid, "state": "pending", "files": [],
                                         "applied_at": rec.get("at"), "applied_commit": rec.get("commit")})
        else:
            todo.append((mid, m, rec))
    if not todo:
        return report
    try:
        s = engine.Session(env)
        s.client.whoami()
    except Exception as e:  # noqa: BLE001 — unreachable/unauthorised: we cannot say "clean"
        report["status"], report["error"] = "error", f"{type(e).__name__}: {e}"
        return report
    for mid, m, rec in todo:
        r = engine.diff(s, manifest.items({"items": m["config"]}))
        files = [{"file": x["file"], "status": x["status"], "diff": x.get("diff") or "",
                  "error": x.get("error") or ""} for x in r["results"]]
        bad = {f["status"] for f in files} - {"same"}
        state = "error" if "error" in bad else ("drift" if bad else "in-sync")
        report["migrations"].append({"migration": mid, "state": state, "files": files,
                                     "applied_at": rec.get("at"), "applied_commit": rec.get("commit")})
    states = {x["state"] for x in report["migrations"]}
    report["status"] = "error" if "error" in states else ("drift" if "drift" in states else "clean")
    return report


def markdown(r: dict) -> str:
    icon = {"clean": "✅", "drift": "⚠️", "error": "❌"}[r["status"]]
    out = [f"## {icon} Configuration drift on `{r['env']}`: {r['status']}", "",
           f"Checked {r['at']} against the version recorded in the ledger (`applied/{r['env']}/<ID>`). "
           "Read-only; only `config:` is compared, not data loads.", ""]
    if r["error"]:
        out += [f"**Could not check:** `{r['error']}`", ""]
    if r["migrations"]:
        out += ["| Migration | State | Applied |", "|---|---|---|"]
        out += [f"| {m['migration']} | {m['state']} | {(m.get('applied_at') or '-')} |" for m in r["migrations"]]
        out.append("")
    for m in r["migrations"]:
        for f in m["files"]:
            if f["status"] == "same":
                continue
            out.append(f"### {m['migration']} — `{f['file']}`: {f['status']}")
            if f["error"]:
                out.append(f"Error: `{f['error']}`")
            if f["diff"]:
                lines = f["diff"].splitlines()
                more = f"\n… {len(lines) - DIFF_LINES} more lines in the drift-{r['env']} artifact" if len(lines) > DIFF_LINES else ""
                out += ["```diff", "\n".join(lines[:DIFF_LINES]) + more, "```"]
            out.append("")
    if r["status"] == "drift":
        out += ["**What to do:** if the live change is wanted, capture it in a new migration "
                "(R-08: never edit an applied one). If not, re-apply: DEV with the deploy-dev workflow, "
                "TEST/PROD through a new migration and promote."]
    return "\n".join(out).rstrip() + "\n"


def main(env: str) -> int:
    r = check(env)
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / f"drift.{env}.json").write_text(json.dumps(r, indent=2) + "\n", encoding="utf-8")
    md = markdown(r)
    (REPORTS / f"drift.{env}.md").write_text(md, encoding="utf-8")
    print(md)
    return {"clean": 0, "drift": 1, "error": 2}[r["status"]]
