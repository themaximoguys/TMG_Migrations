"""Release notes (tools/release.py), against a throwaway git repo. Offline."""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))
import ledger  # noqa: E402
import migrate  # noqa: E402
import release  # noqa: E402

SPEC = """id: {id}
title: "{title}"
owner: someone
ticket: T-1
targets: [dev, test, prod]
data:
  - os: MXAPILOCATION
    file: ./data/l.csv
    key: [location, siteid]
manual:
  - Re-sign the mobile app
rollback: Set the locations to DECOMMISSIONED
"""


def git(cwd, *a):
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class ReleaseNotes(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        git(self.repo, "init", "-q", "-b", "main")
        for k, v in (("user.email", "t@example.com"), ("user.name", "t"),
                     ("tag.gpgSign", "false"), ("commit.gpgSign", "false")):
            git(self.repo, "config", k, v)
        self.saved = (ledger.REPO, migrate.MIGRATIONS, release.REPO)
        ledger.REPO = release.REPO = self.repo
        migrate.MIGRATIONS = self.repo / "migrations"
        self.add("MIG-0001-A", "first")
        self.commit("init")

    def tearDown(self):
        ledger.REPO, migrate.MIGRATIONS, release.REPO = self.saved
        shutil.rmtree(self.repo)

    def add(self, mid, title, csv="location,siteid\nA,S1\n"):
        d = self.repo / "migrations" / mid / "data"
        d.mkdir(parents=True, exist_ok=True)
        (d.parent / "migration.yaml").write_text(SPEC.format(id=mid, title=title))
        (d / "l.csv").write_text(csv)

    def commit(self, msg):
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", msg)

    def tag(self, name):
        git(self.repo, "tag", "-a", name, "-m", name)

    # --- which migrations
    def test_first_release_lists_every_migration(self):
        self.add("MIG-0002-B", "second"); self.commit("b")
        self.tag("v1")
        self.assertIsNone(release.previous_tag("v1"))
        self.assertEqual(release.included("v1", None), ["MIG-0001-A", "MIG-0002-B"])

    def test_later_release_lists_only_changed_migrations(self):
        self.tag("v1")
        self.add("MIG-0002-B", "second"); self.commit("b")
        self.tag("v2")
        self.assertEqual(release.previous_tag("v2"), "v1")
        self.assertEqual(release.included("v2", "v1"), ["MIG-0002-B"])

    def test_previous_tag_ignores_non_release_tags_and_later_tags(self):
        self.tag("v1")
        self.add("MIG-0002-B", "second"); self.commit("b")
        git(self.repo, "tag", "applied/dev/MIG-0002-B")          # not a release tag
        git(self.repo, "tag", "vnext")                           # not v<digit>
        self.tag("v2")
        self.add("MIG-0003-C", "third"); self.commit("c")
        self.tag("v3")
        self.assertEqual(release.previous_tag("v2"), "v1")
        self.assertEqual(release.previous_tag("v3"), "v2")

    # --- content
    def test_rows_show_ledger_state_and_prod_gate(self):
        ledger.record("MIG-0001-A", "dev")
        ledger.record("MIG-0001-A", "test")
        self.tag("v1")
        md = release.notes("v1")
        self.assertIn("MIG-0001-A", md)
        self.assertRegex(md, r"\| current \| current \| - \|")
        self.assertIn("APPLY", md)                             # prod gate would apply
        self.assertIn(ledger.fingerprint("MIG-0001-A")[:12], md)

    def test_not_on_test_yet_is_flagged(self):
        ledger.record("MIG-0001-A", "dev")
        self.tag("v1")
        md = release.notes("v1")
        self.assertIn("BLOCK", md)
        self.assertIn("not applied to test yet", md)

    def test_manual_steps_and_rollback_are_listed(self):
        self.tag("v1")
        md = release.notes("v1")
        self.assertIn("Re-sign the mobile app", md)
        self.assertIn("Set the locations to DECOMMISSIONED", md)

    def test_no_migrations_changed(self):
        self.tag("v1")
        (self.repo / "README.md").write_text("x"); self.commit("docs")
        self.tag("v2")
        self.assertIn("No migration changed", release.notes("v2"))

    def test_spec_text_cannot_break_the_table_or_mention_people(self):
        self.add("MIG-0001-A", "a | b @octocat"); self.commit("t")
        self.tag("v1")
        md = release.notes("v1")
        row = next(line for line in md.splitlines() if line.startswith("| MIG-0001-A"))
        self.assertEqual(row.count(" | "), md.splitlines()[[i for i, l in enumerate(md.splitlines())
                                                              if l.startswith("| Migration")][0]].count(" | "))
        self.assertNotRegex(md, r"(^|[^`\w])@octocat")

    def test_refuses_when_the_tag_is_not_checked_out(self):
        self.tag("v1")
        (self.repo / "README.md").write_text("x"); self.commit("later")
        with self.assertRaises(ValueError):
            release.notes("v1")
        with self.assertRaises(RuntimeError):             # unknown tag
            release.notes("v9")

    def test_rejects_bad_tag_names(self):
        for bad in ("main", "v1;id", "-v1", "../v1", ""):
            with self.subTest(tag=bad), self.assertRaises(ValueError):
                release.notes(bad)


if __name__ == "__main__":
    unittest.main()
