"""End to end: plan and apply MIG-0001-EXAMPLE through the real maxdev engine against an
in-memory Manage REST API (tests/fake_maximo.py). Proves the API path, protection and
failure reporting without a tenant."""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "tools"))
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import license_fixture  # noqa: E402,F401
from fake_maximo import FakeMaximo  # noqa: E402
import migrate  # noqa: E402
from maxdev import client as mxclient, registry  # noqa: E402

MID = "MIG-0001-EXAMPLE"


class E2E(unittest.TestCase):
    def setUp(self):
        self.fake = FakeMaximo(("MHDOMAIN", "MXAPIDOMAIN", "MXAPILOCATION"))
        registry._os_cache.clear()
        self.env = mock.patch.dict(os.environ, {"MAXIMO_BASE_URL": FakeMaximo.base, "MAXIMO_API_KEY": "k",
                                                "MAXIMO_PROTECTED": "false"})
        self.env.start()
        orig_init = mxclient.MaximoClient.__init__
        fake = self.fake

        def init(self_, target, session=None):
            orig_init(self_, target, fake)
        self.patch = mock.patch.object(mxclient.MaximoClient, "__init__", init)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.env.stop()

    def writes(self):
        return [c for c in self.fake.calls if c[0] != "GET"]

    def test_plan_is_read_only(self):
        self.assertEqual(migrate.run(MID, "dev", apply=False), 0)
        self.assertEqual(self.writes(), [], "plan must not POST/PATCH/DELETE")

    def test_apply_creates_config_and_data(self):
        self.assertEqual(migrate.run(MID, "dev", apply=True), 0)
        domains = self.fake.db["mhdomain"] + self.fake.db["mxapidomain"]
        self.assertTrue(any(d.get("domainid") == "TMGMIGSTATUS" for d in domains))
        locs = {r.get("location") for r in self.fake.db["mxapilocation"]}
        self.assertEqual(locs, {"TMG-STORE-01", "TMG-STORE-02"})

    def test_apply_is_idempotent(self):
        self.assertEqual(migrate.run(MID, "dev", apply=True), 0)
        self.assertEqual(migrate.run(MID, "dev", apply=True), 0)
        self.assertEqual(len(self.fake.db["mxapilocation"]), 2, "keyed upsert must not duplicate rows")

    def test_protected_env_refuses_apply(self):
        os.environ["MAXIMO_PROTECTED"] = "true"
        self.assertEqual(migrate.run(MID, "dev", apply=True), 1)
        self.assertEqual(self.writes(), [])

    def test_preflight_ok(self):
        rows = migrate.preflight(migrate.load(MID), "dev")
        self.assertTrue(rows and all(r["status"] == "ok" for r in rows), rows)


class NotBootstrapped(E2E.__bases__[0]):
    """Tenant without the data structure: plan must stop at preflight, before any deploy call."""
    def setUp(self):
        self.fake = FakeMaximo(("MHDOMAIN", "MXAPIDOMAIN"))
        registry._os_cache.clear()
        self.env = mock.patch.dict(os.environ, {"MAXIMO_BASE_URL": FakeMaximo.base, "MAXIMO_API_KEY": "k",
                                                "MAXIMO_PROTECTED": "false"})
        self.env.start()
        orig_init, fake = mxclient.MaximoClient.__init__, self.fake
        self.patch = mock.patch.object(mxclient.MaximoClient, "__init__",
                                       lambda self_, target, session=None: orig_init(self_, target, fake))
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.env.stop()

    def test_plan_stops_not_ready(self):
        self.assertEqual(migrate.run(MID, "dev", apply=True), 1)
        self.assertEqual([c for c in self.fake.calls if c[0] != "GET"], [], "nothing may be written")
        rows = migrate.preflight(migrate.load(MID), "dev")
        self.assertIn("NOT-READY", {r["status"] for r in rows})

    def test_bootstrap_dry_run_writes_nothing(self):
        migrate.bootstrap("dev", apply=False)
        self.assertEqual([c for c in self.fake.calls if c[0] != "GET"], [])

    def test_bootstrap_apply_needs_yes(self):
        self.assertEqual(migrate.main(["bootstrap", "--env", "dev", "--apply"]), 2)


class PipelineFlow(E2E):
    """deploy-dev then promote, as the workflows run it: gate -> apply -> record, per environment."""
    def setUp(self):
        super().setUp()
        import shutil, subprocess, tempfile
        import ledger
        self.ledger = ledger
        self.repo = Path(tempfile.mkdtemp())
        shutil.copytree(migrate.MIGRATIONS / MID, self.repo / "migrations" / MID)
        for a in (["init", "-q", "-b", "main"], ["config", "user.email", "t@example.com"], ["config", "user.name", "t"],
                  ["config", "tag.gpgSign", "false"], ["add", "-A"], ["commit", "-q", "-m", "init"]):
            subprocess.run(["git", *a], cwd=self.repo, check=True, capture_output=True)
        self.saved = (ledger.REPO, migrate.MIGRATIONS)
        ledger.REPO, migrate.MIGRATIONS = self.repo, self.repo / "migrations"
        self.cleanup = lambda: shutil.rmtree(self.repo)

    def tearDown(self):
        self.ledger.REPO, migrate.MIGRATIONS = self.saved
        self.cleanup()
        super().tearDown()

    def step(self, env):
        g = self.ledger.gate(MID, env)
        if g["decision"] != "apply":
            return g["decision"]
        self.assertEqual(migrate.run(MID, env, apply=True), 0)
        self.ledger.record(MID, env)
        return "applied"

    def test_dev_test_prod(self):
        self.assertEqual(self.ledger.gate(MID, "test")["decision"], "block")
        self.assertEqual(self.step("dev"), "applied")
        self.assertEqual(self.step("dev"), "skip", "re-running deploy-dev must not re-apply")
        self.assertEqual(self.step("test"), "applied")
        self.assertEqual(self.step("prod"), "applied")
        self.assertEqual({r["migration"]: (r["dev"], r["test"], r["prod"]) for r in self.ledger.status()},
                         {MID: ("current", "current", "current")})

    def test_failed_apply_is_not_recorded(self):
        os.environ["MAXIMO_PROTECTED"] = "true"           # makes the apply fail
        self.assertEqual(migrate.run(MID, "dev", apply=True), 1)
        self.assertIsNone(self.ledger.record_of(MID, "dev"))
        self.assertEqual(self.ledger.gate(MID, "test")["decision"], "block")


if __name__ == "__main__":
    unittest.main()
