import io
import json
import os
import tempfile
import unittest
from unittest import mock
import zipfile

from app import update as u

REQ = "fastapi==1\n"


def package(version="2.0.0", main="x = 1\n", req=REQ, extra=None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        files = {"app/__init__.py": "", "app/main.py": main, "requirements.txt": req}
        files["app/version.json"] = json.dumps({"version": version})
        for name, text in (files | (extra or {})).items():
            z.writestr("owner-repo-sha/" + name, text)
    return buf.getvalue()


class Folders(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data, self.image = os.path.join(tmp.name, "data"), os.path.join(tmp.name, "image")
        os.makedirs(os.path.join(self.image, "app"))
        self.write("app/version.json", '{"version": "1.9.0"}')
        self.write("requirements.txt", REQ)
        self.current = os.path.join(self.data, "update", "current")

    def write(self, name, text):
        with open(os.path.join(self.image, name), "w") as f:
            f.write(text)

    def install(self, **k):
        return u.install(package(**k), self.data, self.image, "1.9.0")


class UpdateTest(Folders):
    def test_versions_compare_as_numbers(self):
        self.assertGreater(u.vparse("1.10.0"), u.vparse("1.9.9"))

    def test_image_runs_when_nothing_is_installed(self):
        self.assertEqual(u.pick_root(self.data, self.image), self.image)

    def test_installed_version_runs_after_restart(self):
        self.assertEqual(self.install(), "2.0.0")
        self.assertEqual(u.pick_root(self.data, self.image), self.current)

    def test_newer_image_wins_over_old_download(self):
        self.install()
        self.write("app/version.json", '{"version": "2.0.0"}')
        self.assertEqual(u.pick_root(self.data, self.image), self.image)

    def test_version_that_keeps_crashing_is_rolled_back_and_not_reinstalled(self):
        self.install()
        for _ in range(3):
            self.assertEqual(u.pick_root(self.data, self.image), self.current)
        self.assertEqual(u.pick_root(self.data, self.image), self.image)
        self.assertTrue(u.failed(self.data, "2.0.0"))
        self.assertFalse(u.failed(self.data, "2.0.1"))

    def test_healthy_start_clears_crash_count(self):
        self.install()
        for _ in range(5):
            self.assertEqual(u.pick_root(self.data, self.image), self.current)
            u.healthy(self.data, "2.0.0")

    def assertRejected(self, **k):
        with self.assertRaises(u.UpdateError):
            self.install(**k)
        self.assertEqual(u.pick_root(self.data, self.image), self.image)

    def test_code_that_does_not_import_is_rejected(self):
        self.assertRejected(main="import does_not_exist\n")

    def test_changed_dependencies_need_an_image_rebuild(self):
        self.assertRejected(req="fastapi==2\n")

    def test_older_or_same_version_is_rejected(self):
        self.assertRejected(version="1.9.0")

    def test_paths_outside_the_app_folder_are_rejected(self):
        self.assertRejected(extra={"app/../../evil.py": "x"})


class FakeGitHub:
    """Serves the files GitHub offers without its rate-limited API."""

    def __init__(self, version, status=200):
        self.version, self.status = version, status

    def get(self, url, **k):
        host = url.split("/")[2]
        body = {
            "raw.githubusercontent.com": json.dumps({"version": self.version}).encode(),
            "codeload.github.com": package(version=self.version),
        }[host]
        r = mock.AsyncMock(status=self.status)
        r.read.return_value = body
        r.__aenter__.return_value = r
        return r


class CheckTest(Folders, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(u, "VERSION", "1.9.0")
        p.start()
        self.addCleanup(p.stop)

    async def test_newer_release_is_installed(self):
        self.assertEqual(await u.check(FakeGitHub("2.0.0"), self.data, self.image), "2.0.0")
        self.assertEqual(u.pick_root(self.data, self.image), self.current)

    async def test_same_release_is_left_alone(self):
        self.assertIsNone(await u.check(FakeGitHub("1.9.0"), self.data, self.image))

    async def test_github_failure_is_reported(self):
        with self.assertRaisesRegex(u.UpdateError, "503"):
            await u.check(FakeGitHub("2.0.0", 503), self.data, self.image)


if __name__ == "__main__":
    unittest.main()
