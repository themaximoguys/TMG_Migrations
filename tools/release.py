"""Release notes for a `v…` tag. Offline: reads the repo and the ledger tags, never Maximo.

Included migrations: those whose inputs (ledger.inputs) changed since the previous `v…` tag
reachable from this one; the first release lists every migration. For each: the ledger state on
dev/test/prod and what the PROD gate would decide right now, so a release that is not ready
for PROD (e.g. not on TEST yet) says so before anyone runs promote. Then manual steps and rollback.

Text from migration specs goes into a public-ish page: pipes/newlines cannot break the table,
HTML is escaped and @handles are put in code spans so the release never notifies anyone.
"""
from __future__ import annotations

import re
from pathlib import Path

import ledger
import migrate

REPO: Path = migrate.ROOT
TAG_RE = re.compile(r"^v[0-9][0-9A-Za-z._-]{0,40}$")


def _check(tag: str) -> str:
    if not TAG_RE.match(tag or ""):
        raise ValueError(f"not a release tag: {tag!r} (expected v<digit>…)")
    return tag


def _git(*args: str) -> str:
    return ledger._git(*args)


def previous_tag(tag: str) -> str | None:
    """Newest other release tag that is an ancestor of `tag` (version order)."""
    _check(tag)
    names = _git("tag", "-l", "v[0-9]*", "--merged", f"refs/tags/{tag}", "--sort=-v:refname").split()
    return next((n for n in names if n != tag and TAG_RE.match(n)), None)


def included(tag: str, prev: str | None) -> list[str]:
    if prev is None:
        return migrate.all_ids()
    return ledger.changed(f"refs/tags/{prev}", f"refs/tags/{tag}")


def clean(text) -> str:
    """One line of spec text, safe inside a markdown table cell or list item."""
    s = " ".join(str(text or "").split())
    s = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("|", "\\|").replace("`", "'")
    return re.sub(r"@[\w-]+", lambda m: f"`{m.group()}`", s)


def notes(tag: str, prev: str | None = None, *, find_prev: bool = True) -> str:
    _check(tag)
    # fingerprints are read from the work tree: it must be the tagged commit
    if _git("rev-parse", "HEAD").strip() != _git("rev-parse", f"refs/tags/{tag}^{{commit}}").strip():
        raise ValueError(f"check out {tag} first (git checkout {tag}): notes describe the tagged files")
    if prev is None and find_prev:
        prev = previous_tag(tag)
    elif prev is not None:
        _check(prev)
    ids = included(tag, prev)

    out = [f"## Migrations in {tag}", "",
           (f"Changes since **{prev}**" if prev else "First release: every migration") +
           f" — {len(ids)} migration(s).", ""]
    if not ids:
        out += ["No migration changed in this release.", ""]
        return "\n".join(out)

    out += ["Promote each one with **promote** → *Use workflow from* → *Tags* → "
            f"`{tag}` → target `prod`. A `BLOCK` below means promote will refuse it today.", "",
            "| Migration | Title | Ticket | Fingerprint | dev | test | prod | PROD gate |",
            "|---|---|---|---|---|---|---|---|"]
    status = {r["migration"]: r for r in ledger.status()}
    details = []
    for mid in ids:
        m = migrate.load(mid)
        st = status.get(mid, {})
        g = ledger.gate(mid, "prod")
        out.append(f"| {mid} | {clean(m.get('title'))} | {clean(m.get('ticket')) or '-'} | "
                   f"`{g['fingerprint'][:12]}` | {st.get('dev', '-')} | {st.get('test', '-')} | "
                   f"{st.get('prod', '-')} | {g['decision'].upper()}: {clean(g['reason'])} |")
        manual = [clean(x) for x in (m.get("manual") or []) if str(x or "").strip()]
        details += [f"### {mid}", "", "**Manual steps:**", ""]
        details += [f"- {x}" for x in manual] or ["- none"]
        details += ["", f"**Rollback:** {clean(m.get('rollback')) or '(missing)'}", ""]
    out += ["", "States are the ledger tags (`applied/<env>/<ID>`) when these notes were made; "
            "run the **release** workflow again to refresh them.", ""]
    return "\n".join(out + details)


def main(tag: str, prev: str | None, out: str | None) -> int:
    try:
        md = notes(tag, prev)
    except (ValueError, RuntimeError) as e:
        print(f"release-notes: {e}")
        return 2
    if out:
        Path(out).write_text(md, encoding="utf-8")
    else:
        print(md)
    return 0
