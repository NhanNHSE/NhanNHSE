import json
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))
import apply_repo_meta as m  # noqa: E402


class FakeGh:
    def __init__(self, repos):
        self.repos = repos
        self.calls = []

    def __call__(self, args):
        self.calls.append(args)
        if args[:3] == ["gh", "repo", "view"]:
            name = args[3].split("/")[1]
            r = self.repos[name]
            return json.dumps({"description": r["description"],
                               "repositoryTopics": [{"name": t} for t in r["topics"]] or None})
        return ""


class PlanChanges(unittest.TestCase):
    def test_no_change_when_matching(self):
        cur = {"description": "x", "topics": ["a", "b"]}
        self.assertEqual(m.plan_changes(cur, {"description": "x", "topics": ["b", "a"]}), {})

    def test_description_and_topic_diff(self):
        cur = {"description": "", "topics": ["old", "keep"]}
        ch = m.plan_changes(cur, {"description": "new", "topics": ["keep", "add"]})
        self.assertEqual(ch["description"], ("", "new"))
        self.assertEqual(ch["add_topics"], ["add"])
        self.assertEqual(ch["remove_topics"], ["old"])

    def test_omitted_fields_are_left_alone(self):
        self.assertEqual(m.plan_changes({"description": "keep", "topics": ["t"]}, {}), {})


class Validate(unittest.TestCase):
    def test_good_config(self):
        self.assertEqual(m.validate({"owner": "o", "repos": {"r": {"description": "d", "topics": ["a-1"]}}}), [])

    def test_bad_topic_and_too_many(self):
        errs = m.validate({"owner": "o", "repos": {"r": {"topics": ["Bad_Topic"] + [f"t{i}" for i in range(20)]}}})
        self.assertTrue(any("invalid topic" in e for e in errs))
        self.assertTrue(any("more than 20" in e for e in errs))

    def test_real_config_is_valid(self):
        cfg = json.loads((pathlib.Path(m.ROOT) / "repos.json").read_text(encoding="utf-8"))
        self.assertEqual(m.validate(cfg), [])


class Main(unittest.TestCase):
    def _run(self, argv, fake):
        with tempfile.TemporaryDirectory() as d:
            cfg = pathlib.Path(d) / "repos.json"
            cfg.write_text(json.dumps({"owner": "o", "repos": {"r": {"description": "new", "topics": ["a"]}}}),
                           encoding="utf-8")
            code = m.main(argv + ["--config", str(cfg)], runner=fake, log_dir=pathlib.Path(d) / "logs")
            logs = list((pathlib.Path(d) / "logs").glob("apply-*.log"))
        return code, logs

    def test_dry_run_never_edits(self):
        fake = FakeGh({"r": {"description": "old", "topics": []}})
        code, logs = self._run([], fake)
        self.assertEqual(code, 0)
        self.assertEqual(len(logs), 1)
        self.assertFalse(any(c[:3] == ["gh", "repo", "edit"] for c in fake.calls))

    def test_apply_edits_once_then_idempotent(self):
        fake = FakeGh({"r": {"description": "old", "topics": ["x"]}})
        self._run(["--apply"], fake)
        edits = [c for c in fake.calls if c[:3] == ["gh", "repo", "edit"]]
        self.assertEqual(edits, [["gh", "repo", "edit", "o/r", "--description", "new",
                                  "--add-topic", "a", "--remove-topic", "x"]])

        fake2 = FakeGh({"r": {"description": "new", "topics": ["a"]}})
        self._run(["--apply"], fake2)
        self.assertFalse(any(c[:3] == ["gh", "repo", "edit"] for c in fake2.calls))


if __name__ == "__main__":
    unittest.main()
