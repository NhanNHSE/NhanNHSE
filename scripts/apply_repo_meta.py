"""Sync GitHub repo descriptions and topics with repos.json, using the gh CLI.

Dry run by default (prints what would change). Pass --apply to write.
Safe to re-run: repos that already match are left alone.
Every run writes a log to logs/apply-<timestamp>.log.

Usage:
    python scripts/apply_repo_meta.py            # preview
    python scripts/apply_repo_meta.py --apply    # write to GitHub
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import re
import subprocess
import sys
from typing import Callable

ROOT = pathlib.Path(__file__).resolve().parent.parent
TOPIC_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,49}$")
MAX_TOPICS = 20
MAX_DESCRIPTION = 350

Runner = Callable[[list[str]], str]


def run_gh(args: list[str]) -> str:
    result = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", check=False)
    if result.returncode != 0:
        raise RuntimeError(f"{' '.join(args[:4])} failed: {result.stderr.strip()}")
    return result.stdout


def validate(config: dict) -> list[str]:
    errors = []
    if not config.get("owner"):
        errors.append("missing 'owner'")
    for name, want in config.get("repos", {}).items():
        desc = want.get("description")
        if desc is not None and len(desc) > MAX_DESCRIPTION:
            errors.append(f"{name}: description longer than {MAX_DESCRIPTION} chars")
        topics = want.get("topics", [])
        if len(topics) > MAX_TOPICS:
            errors.append(f"{name}: more than {MAX_TOPICS} topics")
        if len(set(topics)) != len(topics):
            errors.append(f"{name}: duplicate topics")
        for t in topics:
            if not TOPIC_RE.match(t):
                errors.append(f"{name}: invalid topic '{t}' (lowercase letters, digits, hyphens; max 50)")
    return errors


def fetch_current(owner: str, name: str, runner: Runner) -> dict:
    raw = runner(["gh", "repo", "view", f"{owner}/{name}", "--json", "description,repositoryTopics"])
    data = json.loads(raw)
    topics = [t["name"] if isinstance(t, dict) else t for t in (data.get("repositoryTopics") or [])]
    return {"description": data.get("description") or "", "topics": topics}


def plan_changes(current: dict, desired: dict) -> dict:
    changes: dict = {}
    want_desc = desired.get("description")
    if want_desc is not None and (current.get("description") or "") != want_desc:
        changes["description"] = (current.get("description") or "", want_desc)
    if "topics" in desired:
        have, want = set(current.get("topics") or []), set(desired["topics"])
        if want - have:
            changes["add_topics"] = sorted(want - have)
        if have - want:
            changes["remove_topics"] = sorted(have - want)
    return changes


def build_edit_command(owner: str, name: str, changes: dict) -> list[str]:
    cmd = ["gh", "repo", "edit", f"{owner}/{name}"]
    if "description" in changes:
        cmd += ["--description", changes["description"][1]]
    for t in changes.get("add_topics", []):
        cmd += ["--add-topic", t]
    for t in changes.get("remove_topics", []):
        cmd += ["--remove-topic", t]
    return cmd


def describe(name: str, changes: dict) -> list[str]:
    if not changes:
        return [f"= {name}: up to date"]
    lines = [f"~ {name}:"]
    if "description" in changes:
        old, new = changes["description"]
        lines += [f"    description: {old or '(empty)'}", f"             -> {new}"]
    if "add_topics" in changes:
        lines.append(f"    + topics: {', '.join(changes['add_topics'])}")
    if "remove_topics" in changes:
        lines.append(f"    - topics: {', '.join(changes['remove_topics'])}")
    return lines


def main(argv: list[str] | None = None, runner: Runner = run_gh, log_dir: pathlib.Path | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default=str(ROOT / "repos.json"))
    parser.add_argument("--apply", action="store_true", help="write changes to GitHub (default: preview only)")
    args = parser.parse_args(argv)

    config = json.loads(pathlib.Path(args.config).read_text(encoding="utf-8"))
    out: list[str] = [f"mode: {'APPLY' if args.apply else 'dry run'}"]
    errors = validate(config)
    exit_code = 0
    if errors:
        out += [f"! {e}" for e in errors]
        exit_code = 2
    else:
        owner = config["owner"]
        for name, desired in config["repos"].items():
            try:
                changes = plan_changes(fetch_current(owner, name, runner), desired)
                out += describe(name, changes)
                if changes and args.apply:
                    runner(build_edit_command(owner, name, changes))
                    out.append("    applied")
            except (RuntimeError, json.JSONDecodeError) as exc:
                out.append(f"! {name}: {exc}")
                exit_code = 1

    text = "\n".join(out)
    print(text)
    log_dir = log_dir or ROOT / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    (log_dir / f"apply-{stamp}.log").write_text(text + "\n", encoding="utf-8")
    return exit_code


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
