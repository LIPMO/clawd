import json
import os
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

TMP = tempfile.mkdtemp(prefix="clawd_test_")
os.environ["CLAWD_CONFIG"] = os.path.join(TMP, "config.json")

from clawd import ClawdError, files  # noqa: E402
from clawd.config import load_config  # noqa: E402
from clawd.server import ClawdServer  # noqa: E402
from clawd.wander import Wanderer  # noqa: E402


def make_tree(root):
    for d in ("a/b/c", "a/d", "e"):
        os.makedirs(os.path.join(root, d), exist_ok=True)
    for f, size in (("a/photo.jpg", 2000), ("a/b/notes.txt", 10), ("a/b/c/film.mp4", 50000), ("e/x.py", 5)):
        with open(os.path.join(root, f), "wb") as fh:
            fh.write(b"x" * size)


class FilesTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(dir=TMP)
        make_tree(self.root)

    def test_list_and_crumbs(self):
        data = files.list_dir(self.root)
        names = [e["name"] for e in data["entries"]]
        self.assertEqual(names, ["a", "e"])
        self.assertEqual(data["crumbs"][-1]["path"], self.root)

    def test_crud(self):
        target = files.make_dir(self.root, "nouveau")
        self.assertTrue(os.path.isdir(target))
        renamed = files.rename(target, "renommé")
        self.assertTrue(renamed.endswith("renommé"))
        with self.assertRaises(ClawdError):
            files.rename(renamed, "../evasion")
        files.delete(renamed)
        self.assertFalse(os.path.exists(renamed))

    def test_upload_target_dedup(self):
        first = files.upload_target(os.path.join(self.root, "e"), "x.py")
        self.assertTrue(first.endswith("x (1).py"))

    def test_search(self):
        r = files.search(self.root, "FILM")
        self.assertEqual([os.path.basename(x["path"]) for x in r["results"]], ["film.mp4"])

    def test_read_text(self):
        self.assertEqual(files.read_text(os.path.join(self.root, "a/b/notes.txt"))["content"], "x" * 10)


class WanderTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(dir=TMP)
        make_tree(self.root)

    def _wait(self, w):
        for _ in range(100):
            if not w.status()["running"]:
                return w.status()
            time.sleep(0.05)
        self.fail("la balade ne se termine pas")

    def test_exploration(self):
        w = Wanderer()
        w.start(self.root, "exploration", max_steps=100)
        s = self._wait(w)
        self.assertEqual(s["dirs"], 6)
        self.assertEqual(s["files"], 4)
        self.assertEqual(s["largest"][0]["size"], 50000)
        self.assertIn("Vidéos", [c["name"] for c in s["categories"]])

    def test_random_walk(self):
        w = Wanderer()
        w.start(self.root, "balade", speed=0, max_steps=40)
        s = self._wait(w)
        self.assertGreater(s["dirs"], 1)
        self.assertTrue(any(j["kind"] == "visit" for j in s["journal"]))


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cfg = load_config()
        cfg.update(host="127.0.0.1", port=0)
        cls.server = ClawdServer(cfg)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.token = cfg["token"]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def call(self, path, body=None, token=True):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode() if body is not None else None)
        if token:
            req.add_header("X-Clawd-Token", self.token)
        with urllib.request.urlopen(req, timeout=10) as res:
            return json.loads(res.read())

    def test_auth_required(self):
        self.assertEqual(self.call("/api/ping", token=False)["app"], "clawd")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.call("/api/system", token=False)
        self.assertEqual(ctx.exception.code, 401)

    def test_system_and_listing(self):
        self.assertIn("memory", self.call("/api/system"))
        self.assertIn("entries", self.call("/api/fs/list?path=" + urllib.request.quote(TMP)))

    def test_static_and_traversal(self):
        with urllib.request.urlopen(self.base + "/") as res:
            self.assertIn(b"Clawd", res.read())
        with self.assertRaises(urllib.error.HTTPError):
            urllib.request.urlopen(self.base + "/%2e%2e/clawd/server.py")


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
