import json
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))
import export_clean_snapshot as m  # noqa: E402


def write(path: pathlib.Path, text: str = "", data: bytes | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if data is not None:
        path.write_bytes(data)
    else:
        path.write_text(text, encoding="utf-8")


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = pathlib.Path(self.tmp.name)
        self.src, self.out, self.logs = t / "src", t / "out", t / "logs"
        self.man_dir = t / "exports"
        write(self.src / "app.py", "URL = 'http://192.168.1.40:6333'\nprint('ok')\n")
        write(self.src / "compose.yml", "- QDRANT_URL=http://192.168.1.40:6333\n")
        write(self.src / "faces" / "alice" / "a.jpg", data=b"\xff\xd8\xff")
        write(self.src / "configs" / "cameras.json", '{"u": "rtsp://admin:pw@cam/1"}')
        write(self.src / "notes" / "internal.md", "secret notes")
        write(self.man_dir / "demo" / "README.md", "# Demo\n")
        write(self.man_dir / "demo.private.txt", "# names\nalice\n")
        self.manifest = self.man_dir / "demo.json"
        self.write_manifest()

    def tearDown(self):
        self.tmp.cleanup()

    def write_manifest(self, **extra):
        data = {
            "exclude": ["faces/", "notes/", "configs/cameras.json"],
            "replace": [
                {"files": "compose.yml", "pattern": r"QDRANT_URL=http://192\.168\.\d+\.\d+:6333",
                 "with": "QDRANT_URL=${QDRANT_URL:-http://localhost:6333}"},
                {"pattern": r"192\.168\.\d{1,3}\.\d{1,3}", "with": "localhost"},
            ],
            "overlay": "demo",
            "forbid_patterns_file": "demo.private.txt",
        }
        data.update(extra)
        self.manifest.write_text(json.dumps(data), encoding="utf-8")

    def run_export(self, *flags):
        return m.main([str(self.manifest), "--src", str(self.src), "--out", str(self.out), *flags],
                      log_dir=self.logs)

    def test_export_excludes_replaces_and_overlays(self):
        self.assertEqual(self.run_export(), 0)
        self.assertFalse((self.out / "faces").exists())
        self.assertFalse((self.out / "notes").exists())
        self.assertFalse((self.out / "configs" / "cameras.json").exists())
        self.assertEqual((self.out / "README.md").read_text(encoding="utf-8"), "# Demo\n")
        self.assertIn("http://localhost:6333", (self.out / "app.py").read_text(encoding="utf-8"))
        self.assertIn("${QDRANT_URL:-http://localhost:6333}",
                      (self.out / "compose.yml").read_text(encoding="utf-8"))
        self.assertEqual(len(list(self.logs.glob("export-*.log"))), 1)

    def test_scan_flags_each_rule_without_printing_secret(self):
        bad = pathlib.Path(self.tmp.name) / "bad"
        write(bad / "a.txt", "rtsp://admin:pw@cam/1\n")
        write(bad / "b.md", "KEY=eyJhbGciOiJIUzI1NiJ9.eyJhY2Nlc3MiOiJtIn0.abcdefghijk\n")
        write(bad / "c.py", "host = '10.0.0.5'\n")
        write(bad / "d.md", "photo of Alice\n")
        write(bad / "e.png", data=b"\x89PNG")
        write(bad / "f.bin", data=b"\x00\xff\xfe\x80")
        self.assertEqual(m.main([str(self.manifest), "--check", str(bad)], log_dir=self.logs), 1)
        log = next(self.logs.glob("export-*.log")).read_text(encoding="utf-8")
        for expected in ["a.txt:1: credentials in URL", "b.md:1: JWT-like token",
                         "c.py:1: private IP address", "d.md:1: listed pattern",
                         "e.png: forbidden file type", "f.bin: binary file"]:
            self.assertIn(expected, log)
        self.assertNotIn("admin:pw", log)
        self.assertNotIn("eyJhbGci", log)

    def test_placeholders_and_public_urls_pass(self):
        ok = pathlib.Path(self.tmp.name) / "ok"
        write(ok / "a.json", '{"rtsp_url": "rtsp://<user>:<password>@<camera-ip>:554/stream1"}\n')
        write(ok / "b.md", "See https://github.com/marcoslucianops/DeepStream-Yolo and 192.168.1.x\n")
        self.assertEqual(m.main([str(self.manifest), "--check", str(ok)], log_dir=self.logs), 0)

    def test_non_empty_out_needs_replace_and_keeps_git(self):
        write(self.out / ".git" / "HEAD", "ref: refs/heads/main\n")
        write(self.out / "stale.txt", "old")
        self.assertEqual(self.run_export(), 2)
        self.assertEqual(self.run_export("--replace"), 0)
        self.assertTrue((self.out / ".git" / "HEAD").exists())
        self.assertFalse((self.out / "stale.txt").exists())

    def test_missing_private_patterns_file_is_config_error(self):
        self.write_manifest(forbid_patterns_file="nope.txt")
        self.assertEqual(self.run_export(), 2)


class ExcludeTests(unittest.TestCase):
    def test_directory_and_glob_patterns(self):
        pats = ["test_faces/", "*.so", "STARTUP_GUIDE.md"]
        self.assertTrue(m.is_excluded("test_faces/A/x.jpg", pats))
        self.assertTrue(m.is_excluded("src/a/lib.so", pats))
        self.assertTrue(m.is_excluded("STARTUP_GUIDE.md", pats))
        self.assertFalse(m.is_excluded("src/test_faces_util.py", pats))


if __name__ == "__main__":
    unittest.main()
