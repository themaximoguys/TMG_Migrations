"""Capture: read-only extract from DEV into src/ + a migration spec. Against the in-memory Manage API
(tests/fake_maximo.py); src/, migrations/ and the ledger point at a throwaway git repo."""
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
import capture  # noqa: E402
import ledger  # noqa: E402
import migrate  # noqa: E402
from maxdev import client as mxclient, registry  # noqa: E402

DOMAIN = {"domainid": "TMGCAP", "domaintype": "ALN", "description": "Captured", "maxtype": "ALN", "length": 10,
          "alndomain": [{"value": "A", "description": "a"}]}


class Capture(unittest.TestCase):
    def setUp(self):
        self.fake = FakeMaximo(("MHDOMAIN", "MXAPIDOMAIN", "MXAPIGROUP", "MXAPILOCATION"))
        self.fake.seed("MHDOMAIN", DOMAIN)
        self.fake.seed("MXAPIGROUP", {"groupname": "TMGPLAN", "maxapps": [
            {"app": "WOTRACK", "sigoption": [{"optionname": "READ", "authorized": True},
                                             {"optionname": "SAVE", "authorized": True},
                                             {"optionname": "DELETE", "authorized": False}]},
            {"app": "ASSET", "sigoption": [{"optionname": "READ", "authorized": True}]},
            {"app": "LOCATION", "sigoption": [{"optionname": "READ", "authorized": False}]}]})
        self.fake.seed("MXAPILOCATION", *[{"location": f"SR{i}", "siteid": "S1", "description": f"Store {i}",
                                           "type": "STOREROOM"} for i in range(3)],
                       {"location": "OTHER", "siteid": "S2", "description": "x", "type": "OPERATING"})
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
        self.assertEqual(capture.parse_items(""), [])           # allowed: a data-only capture
        for bad in ("nosuchtype:X", "domain:", 'domain:A"or"1', "domain:A B:C", "domain:$(id)",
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


    # --- app-rights (group/app pairs; only authorized options; grant-only on deploy)
    def test_apprights_captures_authorized_options_per_app(self):
        r = capture.capture("MIG-0007-CAP", "apprights:TMGPLAN/WOTRACK,TMGPLAN/ASSET")
        f = registry.get("apprights").dir / "TMGPLAN.json"
        self.assertEqual(json.loads(f.read_text()),
                         {"groupname": "TMGPLAN", "rights": {"ASSET": ["READ"], "WOTRACK": ["READ", "SAVE"]}})
        self.assertEqual(migrate.load("MIG-0007-CAP")["config"], [{"apprights": ["TMGPLAN"]}])
        self.assertEqual(migrate.validate("MIG-0007-CAP"), [])
        self.assertIn("TMGPLAN.json", " ".join(r["files"]))
        self.assertEqual(self.writes(), [])

    def test_apprights_keeps_other_apps_already_in_the_file(self):
        capture.capture("MIG-0007-CAP", "apprights:TMGPLAN/ASSET")
        capture.capture("MIG-0007-CAP", "apprights:TMGPLAN/WOTRACK")
        rec = json.loads((registry.get("apprights").dir / "TMGPLAN.json").read_text())
        self.assertEqual(sorted(rec["rights"]), ["ASSET", "WOTRACK"])

    def test_apprights_errors(self):
        for items, why in (("apprights:NOGROUP/WOTRACK", "NOGROUP"), ("apprights:TMGPLAN/LOCATION", "no rights"),
                           ("apprights:TMGPLAN/NOAPP", "NOAPP")):
            with self.subTest(items=items), self.assertRaises(capture.CaptureError) as e:
                capture.capture("MIG-0007-CAP", items)
            self.assertIn(why, str(e.exception))
        for bad in ("apprights:TMGPLAN", "apprights:TMG PLAN/X", 'apprights:A/B"', "apprights:A/B/C"):
            with self.subTest(items=bad), self.assertRaises(ValueError):
                capture.parse_items(bad)

    # --- data export (one object structure per run, where required, keyed)
    DATA = {"os": "MXAPILOCATION", "key": "location,siteid", "select": "location,siteid,description",
            "where": 'siteid="S1" and type="STOREROOM"'}

    def test_data_export_writes_rows_and_spec_entry(self):
        r = capture.capture("MIG-0007-CAP", "", data=dict(self.DATA))
        f = migrate.MIGRATIONS / "MIG-0007-CAP" / "data" / "mxapilocation.json"
        rows = json.loads(f.read_text())
        self.assertEqual(sorted(x["location"] for x in rows), ["SR0", "SR1", "SR2"])
        self.assertEqual(set(rows[0]), {"location", "siteid", "description"})
        m = migrate.load("MIG-0007-CAP")
        self.assertEqual(m["data"], [{"os": "MXAPILOCATION", "file": "./data/mxapilocation.json",
                                      "key": ["location", "siteid"], "all_or_nothing": True}])
        self.assertNotIn("config", [k for k, v in m.items() if v])
        self.assertEqual(migrate.validate("MIG-0007-CAP"), [])
        self.assertEqual(r["data"], {"os": "MXAPILOCATION", "rows": 3, "file": "migrations/MIG-0007-CAP/data/mxapilocation.json"})
        self.assertEqual(self.writes(), [])

    def test_data_export_with_config_items_together(self):
        capture.capture("MIG-0007-CAP", "domain:TMGCAP", data=dict(self.DATA))
        m = migrate.load("MIG-0007-CAP")
        self.assertEqual((m["config"], len(m["data"])), ([{"domain": ["TMGCAP"]}], 1))

    def test_data_export_into_existing_spec_is_reported_not_written(self):
        capture.capture("MIG-0007-CAP", "domain:TMGCAP")
        r = capture.capture("MIG-0007-CAP", "", data=dict(self.DATA))
        self.assertIn("data: MXAPILOCATION ./data/mxapilocation.json", r["missing_in_spec"])

    def test_data_export_refuses_bad_or_unbounded_requests(self):
        bad = [{"where": ""}, {"where": 'siteid="S1" or 1=1'}, {"where": 'siteid="S1\\"'}, {"where": "siteid=S1"},
               {"key": ""}, {"key": "location,assetnum"}, {"select": "*"}, {"select": "location,siteid,desc;x"},
               {"os": "mxapilocation;x"}, {"limit": 0},
               {"where": 'siteid!="x"'}, {"where": 'location="%"'}, {"where": 'location="%" and siteid!="Z"'},
               {"where": "assetnum>0"}, {"os": "MXAPIPERSON"}, {"os": "MXAPIAPIKEY"}, {"os": "MXAPIMAXUSER"},
               {"select": "location,siteid,email"}, {"limit": capture.MAX_ROWS + 1}, {"file": "../x.json"}]
        for b in bad:
            with self.subTest(**{k: str(v) for k, v in b.items()}), self.assertRaises(ValueError):
                capture.capture("MIG-0007-CAP", "", data={**self.DATA, **b})
        self.assertFalse((migrate.MIGRATIONS / "MIG-0007-CAP").exists())
        self.assertEqual(self.fake.calls, [])                    # refused before any call

    def test_data_export_keeps_only_selected_columns(self):
        """Even if the API returns more (child objects, internal fields), only the selected columns are written."""
        orig = mxclient.MaximoClient.query

        def query(self_, *a, **k):
            return [{**r, "extra": "x", "_rowstamp": "1"} for r in orig(self_, *a, **k)]
        with mock.patch.object(mxclient.MaximoClient, "query", query):
            capture.capture("MIG-0007-CAP", "", data=dict(self.DATA))
        rows = json.loads((migrate.MIGRATIONS / "MIG-0007-CAP" / "data" / "mxapilocation.json").read_text())
        self.assertEqual({k for r in rows for k in r}, {"location", "siteid", "description"})

    def test_data_export_narrow_prefix_and_in_are_allowed(self):
        for w in ('siteid="S1" and location="SR%"', 'location in ["SR0","SR1"] and siteid="S1"'):
            with self.subTest(where=w):
                self.assertEqual(capture.check_data({**self.DATA, "where": w})["where"], w)

    def test_data_export_with_no_rows_fails(self):
        with self.assertRaises(capture.CaptureError):
            capture.capture("MIG-0007-CAP", "", data={**self.DATA, "where": 'siteid="NOPE"'})
        self.assertFalse((migrate.MIGRATIONS / "MIG-0007-CAP").exists())

    def test_data_export_hits_the_limit_fails(self):
        with self.assertRaises(capture.CaptureError) as e:
            capture.capture("MIG-0007-CAP", "", data={**self.DATA, "limit": 2})
        self.assertIn("limit", str(e.exception))

    def test_needs_items_or_data(self):
        with self.assertRaises(ValueError):
            capture.capture("MIG-0007-CAP", "")


if __name__ == "__main__":
    unittest.main()
