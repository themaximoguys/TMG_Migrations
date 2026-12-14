"""Offline tests for tools/migrate.py validation and live-write guards. No Maximo needed."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))
import migrate  # noqa: E402

GOOD = """id: {id}
title: t
owner: o
targets: [dev]
config:
  - domain: TMGMIGSTATUS
data:
  - os: MXAPILOCATION
    file: ./data/l.csv
    key: [location, siteid]
rollback: r
"""


class _TmpMigrations(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.orig = migrate.MIGRATIONS
        migrate.MIGRATIONS = self.tmp

    def tearDown(self):
        migrate.MIGRATIONS = self.orig
        shutil.rmtree(self.tmp)

    def make(self, mid="MIG-0099", spec=None, csv="location,siteid\nA,S1\nB,S1\n"):
        d = self.tmp / mid
        (d / "data").mkdir(parents=True)
        (d / "migration.yaml").write_text(spec if spec is not None else GOOD.format(id=mid))
        (d / "data" / "l.csv").write_text(csv)
        return mid


class ValidateTests(_TmpMigrations):
    def test_good_spec_passes(self):
        self.assertEqual(migrate.validate(self.make()), [])

    def test_bundled_migrations_pass(self):
        migrate.MIGRATIONS = self.orig
        for mid in migrate.all_ids():
            self.assertEqual(migrate.validate(mid), [], mid)

    def test_id_must_match_folder(self):
        errs = migrate.validate(self.make(spec=GOOD.format(id="MIG-0001")))
        self.assertTrue(any("must equal folder" in e for e in errs))

    def test_bad_folder_name(self):
        errs = migrate.validate(self.make(mid="mig-1", spec=GOOD.format(id="mig-1")))
        self.assertTrue(any("MIG-0001" in e for e in errs))

    def test_rollback_required(self):
        errs = migrate.validate(self.make(spec=GOOD.format(id="MIG-0099").replace("rollback: r\n", "")))
        self.assertIn("rollback: required", errs)

    def test_unknown_target(self):
        errs = migrate.validate(self.make(spec=GOOD.format(id="MIG-0099").replace("[dev]", "[uat]")))
        self.assertTrue(any(e.startswith("targets") for e in errs))

    def test_unknown_artifact_fails(self):
        errs = migrate.validate(self.make(spec=GOOD.format(id="MIG-0099").replace("TMGMIGSTATUS", "NOPE_NOT_THERE")))
        self.assertTrue(any(e.startswith("config:") for e in errs))

    def test_data_key_required(self):
        errs = migrate.validate(self.make(spec=GOOD.format(id="MIG-0099").replace("    key: [location, siteid]\n", "")))
        self.assertTrue(any("key required" in e for e in errs))

    def test_missing_key_value(self):
        errs = migrate.validate(self.make(csv="location,siteid\nA,\n"))
        self.assertTrue(any("missing key" in e for e in errs))

    def test_duplicate_key(self):
        errs = migrate.validate(self.make(csv="location,siteid\nA,S1\nA,S1\n"))
        self.assertTrue(any("duplicate key" in e for e in errs))

    def test_missing_data_file(self):
        errs = migrate.validate(self.make(spec=GOOD.format(id="MIG-0099").replace("l.csv", "x.csv")))
        self.assertTrue(any("not found" in e for e in errs))

    def test_empty_migration(self):
        spec = "id: MIG-0099\ntitle: t\nowner: o\ntargets: [dev]\nrollback: r\n"
        self.assertIn("nothing to migrate: give config, data or dm", migrate.validate(self.make(spec=spec)))


class RuleWarningTests(_TmpMigrations):
    def codes(self, mid):
        return {w.split(":")[0] for w in migrate.warnings(mid)}

    def test_clean_spec_has_no_warnings(self):
        self.assertEqual(migrate.warnings(self.make()), [])

    def test_ticket_needed_beyond_dev(self):
        self.assertIn("R-10", self.codes(self.make(spec=GOOD.format(id="MIG-0099").replace("[dev]", "[dev, prod]"))))

    def test_pii_columns(self):
        self.assertIn("R-21", self.codes(self.make(csv="location,siteid,email\nA,S1,a@b.c\n")))

    def test_all_or_nothing_off(self):
        spec = GOOD.format(id="MIG-0099").replace("    key: [location, siteid]\n", "    key: [location, siteid]\n    all_or_nothing: false\n")
        self.assertIn("R-19", self.codes(self.make(spec=spec)))

    def test_site_level_needs_siteid(self):
        spec = GOOD.format(id="MIG-0099").replace("key: [location, siteid]", "key: [location]")
        self.assertIn("R-22", self.codes(self.make(spec=spec)))

    def test_large_file(self):
        csv = "location,siteid\n" + "".join(f"L{i},S1\n" for i in range(migrate.MAX_ROWS + 1))
        self.assertIn("R-20", self.codes(self.make(csv=csv)))

    def test_dm_warns(self):
        spec = GOOD.format(id="MIG-0099") + "dm:\n  - zip: ./p.zip\n"
        mid = self.make(spec=spec)
        (self.tmp / mid / "p.zip").write_bytes(b"PK")
        self.assertIn("R-17", self.codes(mid))

    def test_strict_fails_on_warning(self):
        self.make(spec=GOOD.format(id="MIG-0099").replace("[dev]", "[dev, prod]"))
        self.assertEqual(migrate.main(["validate", "MIG-0099"]), 0)
        self.assertEqual(migrate.main(["validate", "--strict", "MIG-0099"]), 1)


class GuardTests(unittest.TestCase):
    def test_apply_needs_yes(self):
        self.assertEqual(migrate.main(["apply", "MIG-0001-EXAMPLE", "--env", "dev"]), 2)

    def test_env_must_be_target(self):
        tmp = Path(tempfile.mkdtemp())
        orig, migrate.MIGRATIONS = migrate.MIGRATIONS, tmp
        try:
            d = tmp / "MIG-0099"; (d / "data").mkdir(parents=True)
            (d / "migration.yaml").write_text(GOOD.format(id="MIG-0099"))
            (d / "data" / "l.csv").write_text("location,siteid\nA,S1\n")
            self.assertEqual(migrate.run("MIG-0099", "prod", apply=False), 2)  # stops before any Maximo call
        finally:
            migrate.MIGRATIONS = orig
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
