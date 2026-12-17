"""Migration Manager packages: create (a write to the source) and download (read-only), through the real
maxdev engine with MaximoClient.request mocked — no tenant. tests/fake_maximo.py has no /api/dm routes
and is synced from upstream, so it is not extended here."""
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "tools"))
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import license_fixture  # noqa: E402,F401
import dm_package  # noqa: E402
import migrate  # noqa: E402
from maxdev import client as mxclient  # noqa: E402

BASE = "https://tenant.example.com/maximo"


def zip_bytes():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("TMGPKG/manifest.xml", "<package/>")
    return buf.getvalue()


class Resp:
    def __init__(self, content=b"", body=None):
        self.content, self._body, self.status_code = content, body, 200

    def json(self):
        return self._body


class DmPackage(unittest.TestCase):
    def setUp(self):
        self.out = Path(tempfile.mkdtemp())
        self.env = mock.patch.dict(os.environ, {"MAXIMO_BASE_URL": BASE, "MAXIMO_API_KEY": "SECRETKEY123",
                                                "MAXIMO_PROTECTED": "false"})
        self.env.start()
        self.calls, self.reply = [], None

        def request(client, method, path, **kw):
            self.calls.append((method, path, kw))
            return self.reply(method, path, kw)
        self.patch = mock.patch.object(mxclient.MaximoClient, "request", request)
        self.patch.start()
        self.dir = mock.patch.object(dm_package, "OUT", self.out)
        self.dir.start()

    def tearDown(self):
        for p in (self.dir, self.patch, self.env):
            p.stop()
        shutil.rmtree(self.out)

    def test_create_without_apply_calls_nothing(self):
        r = dm_package.create("dev", "TMGPKG", apply=False)
        self.assertEqual((r["mode"], self.calls), ("DRY-RUN", []))

    def test_create_refused_on_protected_environment(self):
        os.environ["MAXIMO_PROTECTED"] = "true"
        with self.assertRaises(PermissionError):
            dm_package.create("dev", "TMGPKG", apply=True)
        self.assertEqual(self.calls, [])

    def test_create_posts_and_keeps_the_raw_response_redacted(self):
        self.reply = lambda m, p, kw: {"dmpackageid": 42, "href": f"{BASE}/api/dm/42?apikey=SECRETKEY123"}
        r = dm_package.create("dev", "TMGPKG", readme="ticket T-1", apply=True)
        self.assertEqual(self.calls, [("POST", "api/dm/create",
                                       {"body": {"pkgdefname": "TMGPKG", "readme": "ticket T-1"}})])
        saved = (self.out / "TMGPKG.create.json").read_text(encoding="utf-8")
        self.assertIn("42", saved)
        for secret in ("tenant.example.com", "SECRETKEY123"):
            self.assertNotIn(secret, saved)
            self.assertNotIn(secret, json.dumps(r))

    def test_download_saves_a_verified_zip_read_only(self):
        os.environ["MAXIMO_PROTECTED"] = "true"            # download must work with a read-only key
        self.reply = lambda m, p, kw: Resp(zip_bytes())
        r = dm_package.download("dev", "TMGPKG", "42")
        self.assertEqual([(c[0], c[1], c[2]["params"]) for c in self.calls],
                         [("GET", "api/dm/download", {"dmpackagedef": "TMGPKG", "dmpackageid": "42"})])
        z = self.out / "TMGPKG-42.zip"
        self.assertTrue(zipfile.is_zipfile(z))
        self.assertEqual(r["entries"], ["TMGPKG/manifest.xml"])
        self.assertEqual(len(r["sha256"]), 64)
        self.assertIn(r["sha256"], (self.out / "TMGPKG-42.txt").read_text(encoding="utf-8"))

    def test_download_that_is_not_a_zip_fails_and_leaves_nothing(self):
        self.reply = lambda m, p, kw: Resp(b'{"Error": {"message": "BMXAA0000E at https://tenant.example.com"}}')
        with self.assertRaises(ValueError) as cm:
            dm_package.download("dev", "TMGPKG", "42")
        self.assertNotIn("tenant.example.com", str(cm.exception))
        self.assertEqual(list(self.out.glob("*.zip")), [])

    def test_bad_names_are_refused_before_any_call(self):
        for pkgdef, pid in (("../etc", "1"), ("TMG PKG", "1"), ("TMGPKG", "1;rm"), ("TMGPKG", "../1"), ("", "1")):
            with self.subTest(pkgdef=pkgdef, pid=pid), self.assertRaises(ValueError):
                dm_package.download("dev", pkgdef, pid)
        with self.assertRaises(ValueError):
            dm_package.create("dev", "A/B", apply=True)
        self.assertEqual(self.calls, [])

    def test_cli_exit_codes(self):
        self.reply = lambda m, p, kw: Resp(zip_bytes())
        self.assertEqual(migrate.main(["dm-package", "download", "TMGPKG", "42", "--env", "dev"]), 0)
        self.assertEqual(migrate.main(["dm-package", "create", "TMGPKG", "--env", "dev"]), 0)   # dry run
        self.assertEqual(migrate.main(["dm-package", "download", "bad/name", "42", "--env", "dev"]), 2)


if __name__ == "__main__":
    unittest.main()
