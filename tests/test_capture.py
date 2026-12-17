"""Capture: read-only extract from DEV into src/ + a migration spec. Against the in-memory Manage API
(tests/fake_maximo.py); src/, migrations/ and the ledger point at a throwaway git repo."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "tools"))
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import license_fixture  # noqa: E402,F401
from fake_maximo import FakeMaximo  # noqa: E402
import capture  # noqa: E402
import ledger  # noqa: E402
import migrate  # noqa: E402
from maxdev import client as mxclient, registry  # noqa: E402

DOMAIN = {"domainid": "TMGCAP", "domaintype": "ALN", "description": "Captured", "maxtype": "ALN", "length": 10,
          "alndomain": [{"value": "A", "description": "a"}]}


class Capture(unittest.TestCase):
    def setUp(self):
        self.fake = FakeMaximo(("MHDOMAIN", "MXAPIDOMAIN"))
        self.fake.seed("MHDOMAIN", DOMAIN)
        registry._os_cache.clear()
        self.env = mock.patch.dict(os.environ, {"MAXIMO_BASE_URL": FakeMaximo.base, "MAXIMO_API_KEY": "k",
                                                "MAXIMO_PROTECTED": "true"})
        self.env.start()
        orig_init, fake = mxclient.MaximoClient.__init__, self.fake

        def init(self_, target, session=None):
            orig_init(self_, target, fake)
        self.patches = [mock.patch.object(mxclient.MaximoClient, "__init__", init)]
        self.repo = Path(tempfile.mkdtemp())
        src = self.repo / "src"
        self.patches += [mock.patch.object(registry, "SRC", src),
                         mock.patch.object(registry, "PREDEPLOY", src / "00_predeployment"),
                         mock.patch.object(registry, "ROOTS", [src / "00_predeployment", src])]
        for p in self.patches:
            p.start()
        (self.repo / "migrations").mkdir()
        self.git("init", "-q", "-b", "main")
        for k, v in (("user.email", "t@example.com"), ("user.name", "t"), ("tag.gpgSign", "false"),
                     ("commit.gpgSign", "false")):
            self.git("config", k, v)
        self.saved = (ledger.REPO, migrate.MIGRATIONS)
        ledger.REPO, migrate.MIGRATIONS = self.repo, self.repo / "migrations"

    def tearDown(self):
        ledger.REPO, migrate.MIGRATIONS = self.saved
        for p in reversed(self.patches):
            p.stop()
        self.env.stop()
        shutil.rmtree(self.repo)

    def git(self, *a):
        subprocess.run(["git", *a], cwd=self.repo, check=True, capture_output=True)

    def writes(self):
        return [c for c in self.fake.calls if c[0] != "GET" or c[2]]

    # --- item parsing
    def test_parse_items(self):
        self.assertEqual(capture.parse_items("domain:TMGCAP autoscript:A.SAVE,B\n object:WORKORDER;"),
                         [("domain", ["TMGCAP"]), ("autoscript", ["A.SAVE", "B"]), ("object", ["WORKORDER"])])

    def test_parse_items_rejects_bad_input(self):
        for bad in ("", "nosuchtype:X", "domain:", 'domain:A"or"1', "domain:A B:C", "domain:$(id)",
                    "domain:../x", " ".join(f"domain:D{i}" for i in range(41))):
            with self.subTest(items=bad), self.assertRaises(ValueError):
                capture.parse_items(bad)

    # --- capture
    def test_new_migration_gets_files_and_a_valid_spec(self):
        r = capture.capture("MIG-0007-CAP", "domain:TMGCAP", owner="someone")
        self.assertTrue(r["created"])
        self.assertEqual(r["missing_in_spec"], [])
        self.assertTrue(any(f.endswith("TMGCAP.json") for f in r["files"]))
        self.assertTrue((registry.SRC / "03-domains").exists() or any(registry.SRC.rglob("TMGCAP.json")))
        m = migrate.load("MIG-0007-CAP")
        self.assertEqual(m["config"], [{"domain": ["TMGCAP"]}])
        self.assertEqual(m["owner"], "someone")
        self.assertEqual(migrate.validate("MIG-0007-CAP"), [])
        self.assertEqual(self.writes(), [])                      # read-only

    def test_unknown_name_fails_and_writes_no_spec(self):
        with self.assertRaises(capture.CaptureError) as e:
            capture.capture("MIG-0007-CAP", "domain:TMGCAP,NOSUCH")
        self.assertIn("NOSUCH", str(e.exception))
        self.assertFalse((migrate.MIGRATIONS / "MIG-0007-CAP").exists())

    def test_refuses_a_migration_already_on_test(self):
        capture.capture("MIG-0007-CAP", "domain:TMGCAP")
        self.git("add", "-A"); self.git("commit", "-q", "-m", "m")
        ledger.record("MIG-0007-CAP", "dev"); ledger.record("MIG-0007-CAP", "test")
        self.fake.calls.clear()
        with self.assertRaises(capture.CaptureError) as e:
            capture.capture("MIG-0007-CAP", "domain:TMGCAP")
        self.assertIn("R-08", str(e.exception))
        self.assertEqual(self.fake.calls, [])                    # refused before touching Maximo

    def test_existing_spec_is_not_rewritten(self):
        capture.capture("MIG-0007-CAP", "domain:TMGCAP")
        spec = migrate.spec_path("MIG-0007-CAP")
        spec.write_text(spec.read_text().replace('title: "TODO', 'title: "Mine'))
        before = spec.read_text()
        self.fake.seed("MHDOMAIN", {**DOMAIN, "domainid": "TMGCAP2"})
        r = capture.capture("MIG-0007-CAP", "domain:TMGCAP2")
        self.assertFalse(r["created"])
        self.assertEqual(spec.read_text(), before)
        self.assertEqual(r["missing_in_spec"], ["domain: TMGCAP2"])

    def test_bad_ids_rejected(self):
        for bad in ("MIG-1", "mig-0001", "MIG-0001-a b", "../MIG-0001"):
            with self.subTest(mid=bad), self.assertRaises(ValueError):
                capture.capture(bad, "domain:TMGCAP")

    def test_summary_lists_files_and_todo(self):
        r = capture.capture("MIG-0007-CAP", "domain:TMGCAP")
        md = capture.markdown(r)
        self.assertIn("MIG-0007-CAP", md)
        self.assertIn("TMGCAP.json", md)
        self.assertIn("TODO", md)


if __name__ == "__main__":
    unittest.main()
