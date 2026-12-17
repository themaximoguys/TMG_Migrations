"""Drift: live config vs the version the ledger says each environment has. Read-only, against the
in-memory Manage API (tests/fake_maximo.py) and a throwaway git repo for the ledger."""
import json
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
import drift  # noqa: E402
import ledger  # noqa: E402
import migrate  # noqa: E402
from maxdev import client as mxclient, registry  # noqa: E402

MID = "MIG-0001-EXAMPLE"


class Drift(unittest.TestCase):
    def setUp(self):
        self.fake = FakeMaximo(("MHDOMAIN", "MXAPIDOMAIN", "MXAPILOCATION"))
        registry._os_cache.clear()
        self.env = mock.patch.dict(os.environ, {"MAXIMO_BASE_URL": FakeMaximo.base, "MAXIMO_API_KEY": "k",
                                                "MAXIMO_PROTECTED": "false"})
        self.env.start()
        orig_init, fake = mxclient.MaximoClient.__init__, self.fake

        def init(self_, target, session=None):
            orig_init(self_, target, fake)
        self.patch = mock.patch.object(mxclient.MaximoClient, "__init__", init)
        self.patch.start()
        self.repo = Path(tempfile.mkdtemp())
        shutil.copytree(migrate.MIGRATIONS / MID, self.repo / "migrations" / MID)
        self.git("init", "-q", "-b", "main")
        for a in (["config", "user.email", "t@example.com"], ["config", "user.name", "t"],
                  ["config", "tag.gpgSign", "false"], ["add", "-A"], ["commit", "-q", "-m", "init"]):
            self.git(*a)
        self.saved = (ledger.REPO, migrate.MIGRATIONS)
        ledger.REPO, migrate.MIGRATIONS = self.repo, self.repo / "migrations"

    def tearDown(self):
        ledger.REPO, migrate.MIGRATIONS = self.saved
        shutil.rmtree(self.repo)
        self.patch.stop()
        self.env.stop()

    def git(self, *a):
        subprocess.run(["git", *a], cwd=self.repo, check=True, capture_output=True)

    def deploy(self, env="dev"):
        self.assertEqual(migrate.run(MID, env, apply=True), 0)
        ledger.record(MID, env)

    def live_domain(self):
        rows = self.fake.db["mhdomain"] + self.fake.db["mxapidomain"]
        return next(r for r in rows if r.get("domainid") == "TMGMIGSTATUS")

    def check(self, env="dev"):
        os.environ["MAXIMO_PROTECTED"] = "true"          # drift must work on a read-only environment
        before = len([c for c in self.fake.calls if c[0] != "GET"])
        r = drift.check(env)
        self.assertEqual(len([c for c in self.fake.calls if c[0] != "GET"]), before, "drift must never write")
        return r

    def test_clean_after_deploy(self):
        self.deploy()
        r = self.check()
        self.assertEqual(r["status"], "clean")
        self.assertEqual([m["state"] for m in r["migrations"]], ["in-sync"])

    def test_changed_in_maximo_is_drift(self):
        self.deploy()
        self.live_domain()["description"] = "edited by hand in Maximo"
        r = self.check()
        self.assertEqual(r["status"], "drift")
        m = r["migrations"][0]
        self.assertEqual(m["state"], "drift")
        self.assertEqual([(f["file"], f["status"]) for f in m["files"]],
                         [("src/03-domains/TMGMIGSTATUS.json", "changed")])
        self.assertIn("edited by hand in Maximo", m["files"][0]["diff"])

    def test_deleted_in_maximo_is_drift(self):
        self.deploy()
        for k in ("mhdomain", "mxapidomain"):
            self.fake.db[k] = [r for r in self.fake.db[k] if r.get("domainid") != "TMGMIGSTATUS"]
        r = self.check()
        self.assertEqual((r["status"], r["migrations"][0]["files"][0]["status"]), ("drift", "missing-live"))

    def test_not_applied_is_not_checked(self):
        r = self.check("test")                            # nothing recorded on test
        self.assertEqual(r["status"], "clean")
        self.assertEqual(r["migrations"], [{"migration": MID, "state": "not-applied", "files": []}])

    def test_repo_ahead_of_environment_is_pending_not_drift(self):
        self.deploy()
        spec = self.repo / "migrations" / MID / "migration.yaml"
        spec.write_text(spec.read_text(encoding="utf-8").replace("ticket: EXAMPLE-1", "ticket: EXAMPLE-2"), encoding="utf-8")
        self.live_domain()["description"] = "would look like drift if we compared"
        r = self.check()
        self.assertEqual((r["status"], r["migrations"][0]["state"]), ("clean", "pending"))

    def test_unreachable_is_error(self):
        self.deploy()
        os.environ["MAXIMO_BASE_URL"] = ""
        os.environ["MAXIMO_PROTECTED"] = "true"
        self.assertEqual(drift.check("dev")["status"], "error")

    def test_errors_never_publish_tenant_url_or_key(self):
        """The issue body is created through the API, so Actions log masking does not apply to it."""
        self.deploy()
        os.environ["MAXIMO_PROTECTED"] = "true"
        url, key = FakeMaximo.base, "k"
        os.environ["MAXDEV_LICENSE"] = "LICENSE-SECRET-TEXT"
        leak = f"HTTPSConnectionPool(host='{url.split('//')[1].split('/')[0]}'): {url}/api/os/x?apikey=SECRETKEY123&lean=1 LICENSE-SECRET-TEXT"
        with mock.patch("maxdev.engine.Session", side_effect=ConnectionError(leak)):
            r = drift.check("dev")
        with mock.patch("maxdev.engine.diff", return_value={"results": [{"file": "f", "status": "error", "error": leak}]}):
            r2 = drift.check("dev")
        for text in (json.dumps(r), drift.markdown(r), json.dumps(r2), drift.markdown(r2)):
            for secret in (url, url.split("//")[1].split("/")[0], "SECRETKEY123", "LICENSE-SECRET-TEXT"):
                self.assertNotIn(secret, text)
        self.assertEqual(r["status"], "error")
        self.assertIn("ConnectionError", r["error"])

    def test_summary_carries_no_live_values(self):
        """Issue body / job summary: permanent and e-mailed, so states only — diffs stay in the artifact."""
        self.deploy()
        self.live_domain()["description"] = "LIVE-VALUE-ONLY-IN-ARTIFACT"
        r = self.check()
        self.assertIn("LIVE-VALUE-ONLY-IN-ARTIFACT", drift.markdown(r))
        summary = drift.markdown(r, diffs=False)
        self.assertNotIn("LIVE-VALUE-ONLY-IN-ARTIFACT", summary)
        self.assertIn("src/03-domains/TMGMIGSTATUS.json: changed", summary)
        self.assertIn("artifact", summary)

    def test_backticks_in_live_values_cannot_break_out_of_the_code_block(self):
        self.deploy()
        self.live_domain()["description"] = "```\n## injected heading\n```"
        md = drift.markdown(self.check())
        fences = [ln for ln in md.splitlines() if ln.startswith("```")]
        self.assertTrue(fences and all(len(f.rstrip("diff")) >= 4 for f in fences), fences)
        inside = md.split(fences[0], 1)[1].split("\n" + fences[1].rstrip("diff") + "\n", 1)[0]
        self.assertIn("## injected heading", inside, "the injected text must stay inside the fenced block")

    def test_report_and_exit_codes(self):
        self.deploy()
        self.live_domain()["description"] = "x"
        out = Path(tempfile.mkdtemp())
        try:
            os.environ["MAXIMO_PROTECTED"] = "true"
            with mock.patch.object(drift, "REPORTS", out):
                self.assertEqual(migrate.main(["drift", "--env", "dev"]), 1)
            report = json.loads((out / "drift.dev.json").read_text(encoding="utf-8"))
            md = (out / "drift.dev.md").read_text(encoding="utf-8")
            self.assertEqual(report["status"], "drift")
            self.assertIn("MIG-0001-EXAMPLE", md)
            self.assertIn("```diff", md)
            self.assertTrue((out / "drift.dev.summary.md").exists())
        finally:
            shutil.rmtree(out)


if __name__ == "__main__":
    unittest.main()
