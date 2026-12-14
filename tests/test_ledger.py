"""Ledger + promotion gate, against a throwaway git repo. Offline."""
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

SPEC = """id: {id}
title: t
owner: o
ticket: T-1
targets: {targets}
data:
  - os: MXAPILOCATION
    file: ./data/l.csv
    key: [location, siteid]
rollback: r
"""


def git(cwd, *a):
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.email", "t@example.com")
        git(self.repo, "config", "user.name", "t")
        git(self.repo, "config", "tag.gpgSign", "false")
        git(self.repo, "config", "commit.gpgSign", "false")
        self.saved = (ledger.REPO, migrate.MIGRATIONS)
        ledger.REPO = self.repo
        migrate.MIGRATIONS = self.repo / "migrations"
        self.add("MIG-0001", "[dev, test, prod]", "location,siteid\nA,S1\n")
        self.base = self.commit("init")

    def tearDown(self):
        ledger.REPO, migrate.MIGRATIONS = self.saved
        shutil.rmtree(self.repo)

    def add(self, mid, targets, csv):
        d = self.repo / "migrations" / mid / "data"
        d.mkdir(parents=True, exist_ok=True)
        (d.parent / "migration.yaml").write_text(SPEC.format(id=mid, targets=targets))
        (d / "l.csv").write_text(csv)

    def commit(self, msg):
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", msg)
        return git(self.repo, "rev-parse", "HEAD")

    def edit_data(self, csv):
        (self.repo / "migrations/MIG-0001/data/l.csv").write_text(csv)
        return self.commit("edit")

    def decision(self, env):
        return ledger.gate("MIG-0001", env)["decision"]

    # --- fingerprint
    def test_fingerprint_stable_and_content_based(self):
        a = ledger.fingerprint("MIG-0001")
        self.assertEqual(a, ledger.fingerprint("MIG-0001"))
        (self.repo / "migrations/MIG-0001/data/l.csv").write_text("location,siteid\r\nA,S1\r\n")
        self.assertEqual(a, ledger.fingerprint("MIG-0001"), "CRLF must not change the fingerprint")
        (self.repo / "migrations/MIG-0001/data/l.csv").write_text("location,siteid\nB,S1\n")
        self.assertNotEqual(a, ledger.fingerprint("MIG-0001"))

    def test_config_files_are_inputs(self):
        spec = self.repo / "migrations/MIG-0001/migration.yaml"
        spec.write_text(spec.read_text() + "config:\n  - domain: TMGMIGSTATUS\n")
        self.assertTrue(any(p.name == "TMGMIGSTATUS.json" for p in ledger.inputs("MIG-0001")))

    # --- promotion order
    def test_fresh_migration(self):
        self.assertEqual(self.decision("dev"), "apply")
        self.assertEqual(self.decision("test"), "block")
        self.assertEqual(self.decision("prod"), "block")

    def test_promote_in_order(self):
        ledger.record("MIG-0001", "dev")
        self.assertEqual(self.decision("dev"), "skip")
        self.assertEqual(self.decision("test"), "apply")
        self.assertEqual(self.decision("prod"), "block", "prod needs test first")
        ledger.record("MIG-0001", "test")
        self.assertEqual(self.decision("prod"), "apply")
        ledger.record("MIG-0001", "prod")
        self.assertEqual(self.decision("prod"), "skip")

    def test_test_must_get_the_version_dev_got(self):
        ledger.record("MIG-0001", "dev")
        self.edit_data("location,siteid\nA,S1\nB,S1\n")
        g = ledger.gate("MIG-0001", "test")
        self.assertEqual(g["decision"], "block")
        self.assertIn("different version", g["reason"])

    def test_dev_is_mutable(self):
        ledger.record("MIG-0001", "dev")
        self.edit_data("location,siteid\nA,S1\nB,S1\n")
        self.assertEqual(self.decision("dev"), "apply")
        ledger.record("MIG-0001", "dev")       # re-tag must succeed (moves the dev tag)
        self.assertEqual(self.decision("dev"), "skip")

    def test_test_is_immutable(self):
        ledger.record("MIG-0001", "dev")
        ledger.record("MIG-0001", "test")
        self.edit_data("location,siteid\nA,S1\nB,S1\n")
        ledger.record("MIG-0001", "dev")
        g = ledger.gate("MIG-0001", "test")
        self.assertEqual(g["decision"], "block")
        self.assertIn("R-08", g["reason"])

    def test_target_not_listed(self):
        self.add("MIG-0002", "[dev]", "location,siteid\nA,S1\n")
        self.commit("m2")
        self.assertEqual(ledger.gate("MIG-0002", "test")["decision"], "block")

    def test_skipped_environment_in_targets(self):
        self.add("MIG-0003", "[dev, prod]", "location,siteid\nA,S1\n")
        self.commit("m3")
        ledger.record("MIG-0003", "dev")
        self.assertEqual(ledger.gate("MIG-0003", "prod")["decision"], "apply",
                         "previous target is dev when test is not listed")

    # --- record contents
    def test_record_contents(self):
        ledger.record("MIG-0001", "dev")
        r = ledger.record_of("MIG-0001", "dev")
        self.assertEqual(r["fingerprint"], ledger.fingerprint("MIG-0001"))
        self.assertEqual(r["commit"], git(self.repo, "rev-parse", "HEAD"))

    # --- change detection
    def test_changed(self):
        self.assertEqual(ledger.changed(self.base), [])
        self.edit_data("location,siteid\nZ,S1\n")
        self.add("MIG-0002", "[dev]", "location,siteid\nA,S1\n")
        self.commit("more")
        self.assertEqual(ledger.changed(self.base), ["MIG-0001", "MIG-0002"])

    def test_status(self):
        ledger.record("MIG-0001", "dev")
        self.assertEqual(ledger.status()[0], {"migration": "MIG-0001", "dev": "current", "test": "-", "prod": "-"})
        self.edit_data("location,siteid\nZ,S1\n")
        self.assertEqual(ledger.status()[0]["dev"], "OUTDATED")


class CliTests(unittest.TestCase):
    def test_gate_exit_codes(self):
        self.assertEqual(migrate.main(["gate", "MIG-0001-EXAMPLE", "--env", "dev"]) in (0,), True)
        self.assertEqual(migrate.main(["gate", "MIG-0001-EXAMPLE", "--env", "prod"]), 1)


if __name__ == "__main__":
    unittest.main()
