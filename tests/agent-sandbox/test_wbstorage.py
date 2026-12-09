"""wbstorage.py: Cloud Storage objects by gs:// URL, with literal slashes in the object path."""
import importlib.util
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "features" / "src" / "agent-sandbox" / "sandbox" / "wbstorage.py"
spec = importlib.util.spec_from_file_location("wbstorage", SCRIPT)
wbstorage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wbstorage)


class WbStorageTests(unittest.TestCase):
    def test_urls_keep_the_slashes_of_the_object_name(self):
        self.assertEqual(wbstorage.object_url("gs://my-bucket/folder/sub/file name.csv"),
                         "https://storage.googleapis.com/my-bucket/folder/sub/file%20name.csv")
        self.assertNotIn("%2F", wbstorage.object_url("gs://b/a/b/c"))

    def test_split(self):
        self.assertEqual(wbstorage.split("gs://b/a/b"), ("b", "a/b"))
        self.assertEqual(wbstorage.split("gs://b/"), ("b", ""))
        self.assertEqual(wbstorage.split("gs://b"), ("b", ""))
        for bad in ("s3://b/a", "b/a", "gs:///a", 3):
            with self.assertRaises(ValueError):
                wbstorage.split(bad)
        with self.assertRaises(ValueError):
            wbstorage.object_url("gs://b/")


class FakeResponse:
    def __init__(self, body):
        self.status_code, self._body, self.text = 200, body, ""

    def json(self):
        return self._body


class FakeSession:
    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, dict(params or {})))
        return FakeResponse(self.pages[len(self.calls) - 1])


class ListingTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, wbstorage, "_session", getattr(wbstorage, "_session", None))

    def test_sizes_and_names_come_from_the_same_paged_listing(self):
        wbstorage._session = FakeSession([
            {"items": [{"name": "cram/a.cram", "size": "14437718353"}], "nextPageToken": "t1"},
            {"items": [{"name": "cram/a.cram.crai", "size": "1250777"}]},
        ])
        self.assertEqual(wbstorage.sizes("gs://genomes/cram/"),
                         {"gs://genomes/cram/a.cram": 14437718353, "gs://genomes/cram/a.cram.crai": 1250777})
        calls = wbstorage._session.calls
        self.assertEqual(calls[0][0], "https://storage.googleapis.com/storage/v1/b/genomes/o")
        self.assertEqual(calls[0][1]["prefix"], "cram/")
        self.assertEqual(calls[1][1]["pageToken"], "t1")
        wbstorage._session = FakeSession([{"items": [{"name": "x", "size": "3"}, {"name": "y"}]}])
        self.assertEqual(wbstorage.list_objects("gs://b/"), ["gs://b/x", "gs://b/y"])


if __name__ == "__main__":
    unittest.main()
