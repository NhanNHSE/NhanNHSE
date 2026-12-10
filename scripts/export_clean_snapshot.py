"""Export a sanitized snapshot of a repository for public release.

Copies the tracked files of a source checkout, drops excluded paths, rewrites
text with regex replacements, lays an overlay folder on top, then scans the
result and fails if anything forbidden remains: credentials inside URLs,
JWT-like tokens, private IP addresses, image/model/binary files, and any extra
patterns (e.g. colleagues' names) listed in a local, git-ignored file.

Usage:
    python scripts/export_clean_snapshot.py MANIFEST --src CHECKOUT --out DIR [--replace]
    python scripts/export_clean_snapshot.py MANIFEST --check DIR

--replace empties DIR first but keeps DIR/.git, so a re-export can be committed.
Exit codes: 0 clean, 1 forbidden content found, 2 usage or config error.
Every run writes logs/export-<timestamp>.log. Findings name the file, line and
rule only; the matched text is never printed.
"""

from __future__ import annotations

import argparse
import datetime as dt
import fnmatch
import json
import pathlib
import re
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent

DEFAULT_RULES = [
    (r"[a-z][a-z0-9+.-]*://[^/\s:@'\"<>]+:[^@\s'\"<>]+@", "credentials in URL"),
    (r"eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{2,}\.[A-Za-z0-9_-]{8,}", "JWT-like token"),
    (r"\b(?:10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}|172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2})\b",
     "private IP address"),
]
FORBIDDEN_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".heic",
    ".mp4", ".avi", ".mkv", ".mov", ".h264",
    ".so", ".dll", ".engine", ".plan", ".trt", ".onnx", ".pt", ".pth", ".whl",
}


class ConfigError(Exception):
    pass


def load_manifest(path: pathlib.Path) -> dict:
    manifest = json.loads(path.read_text(encoding="utf-8"))
    base = path.parent
    extra = []
    pfile = manifest.get("forbid_patterns_file")
    if pfile:
        p = base / pfile
        if not p.is_file():
            raise ConfigError(f"forbid_patterns_file not found: {p}")
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                extra.append((line, "listed pattern"))
    rules = []
    for pattern, label in DEFAULT_RULES + extra:
        try:
            rules.append((re.compile(pattern, re.IGNORECASE if label == "listed pattern" else 0), label))
        except re.error as exc:
            raise ConfigError(f"bad pattern {pattern!r}: {exc}") from exc
    overlay = manifest.get("overlay")
    return {
        "exclude": manifest.get("exclude", []),
        "replace": manifest.get("replace", []),
        "overlay": (base / overlay) if overlay else None,
        "rules": rules,
    }


def is_excluded(rel: str, patterns: list[str]) -> bool:
    for pat in patterns:
        if pat.endswith("/"):
            if rel.startswith(pat) or rel == pat[:-1]:
                return True
        elif fnmatch.fnmatchcase(rel, pat):
            return True
    return False


def list_source_files(src: pathlib.Path) -> list[str]:
    try:
        out = subprocess.run(["git", "-C", str(src), "ls-files", "-z"],
                             capture_output=True, check=True).stdout
        names = [n for n in out.decode("utf-8").split("\0") if n]
    except (subprocess.CalledProcessError, FileNotFoundError):
        names = [p.relative_to(src).as_posix() for p in src.rglob("*")
                 if p.is_file() and ".git" not in p.relative_to(src).parts]
    return sorted(n for n in names if (src / n).is_file())


def prepare_out(out: pathlib.Path, replace: bool) -> None:
    if out.exists() and any(out.iterdir()):
        if not replace:
            raise ConfigError(f"{out} is not empty (pass --replace to refresh it; .git is kept)")
        for child in out.iterdir():
            if child.name == ".git":
                continue
            shutil.rmtree(child) if child.is_dir() else child.unlink()
    out.mkdir(parents=True, exist_ok=True)


def apply_replacements(out: pathlib.Path, rel: str, replacements: list[dict]) -> None:
    path = out / rel
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return
    new = text
    for r in replacements:
        if r.get("files") and not fnmatch.fnmatchcase(rel, r["files"]):
            continue
        new = re.sub(r["pattern"], r["with"], new)
    if new != text:
        path.write_text(new, encoding="utf-8", newline="")


def export(src: pathlib.Path, out: pathlib.Path, cfg: dict, replace: bool) -> list[str]:
    prepare_out(out, replace)
    copied = []
    for rel in list_source_files(src):
        if is_excluded(rel, cfg["exclude"]):
            continue
        dest = out / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src / rel, dest)
        apply_replacements(out, rel, cfg["replace"])
        copied.append(rel)
    if cfg["overlay"]:
        if not cfg["overlay"].is_dir():
            raise ConfigError(f"overlay folder not found: {cfg['overlay']}")
        for p in sorted(cfg["overlay"].rglob("*")):
            if p.is_file():
                rel = p.relative_to(cfg["overlay"]).as_posix()
                dest = out / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, dest)
                copied.append(f"{rel} (overlay)")
    return copied


def scan(root: pathlib.Path, rules: list) -> list[str]:
    findings = []
    for p in sorted(root.rglob("*")):
        if not p.is_file() or ".git" in p.relative_to(root).parts:
            continue
        rel = p.relative_to(root).as_posix()
        if p.suffix.lower() in FORBIDDEN_EXTENSIONS:
            findings.append(f"{rel}: forbidden file type {p.suffix.lower()}")
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            findings.append(f"{rel}: binary file (cannot be scanned)")
            continue
        for no, line in enumerate(text.splitlines(), 1):
            for rx, label in rules:
                if rx.search(line):
                    findings.append(f"{rel}:{no}: {label}")
    return findings


def main(argv: list[str] | None = None, log_dir: pathlib.Path | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("manifest")
    parser.add_argument("--src")
    parser.add_argument("--out")
    parser.add_argument("--check", help="only scan this folder")
    parser.add_argument("--replace", action="store_true")
    args = parser.parse_args(argv)

    lines: list[str] = []
    code = 0
    try:
        cfg = load_manifest(pathlib.Path(args.manifest))
        if args.check:
            target = pathlib.Path(args.check)
            lines.append(f"mode: check {target}")
        elif args.src and args.out:
            target = pathlib.Path(args.out)
            lines.append(f"mode: export {args.src} -> {target}")
            copied = export(pathlib.Path(args.src), target, cfg, args.replace)
            lines.append(f"copied {len(copied)} files")
        else:
            raise ConfigError("give --src and --out, or --check")
        findings = scan(target, cfg["rules"])
        if findings:
            code = 1
            lines.append(f"FORBIDDEN CONTENT: {len(findings)} finding(s)")
            lines += [f"  ! {f}" for f in findings]
        else:
            lines.append("scan: clean")
    except (ConfigError, json.JSONDecodeError, OSError) as exc:
        code = 2
        lines.append(f"error: {exc}")

    text = "\n".join(lines)
    print(text)
    log_dir = log_dir or ROOT / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    (log_dir / f"export-{stamp}.log").write_text(text + "\n", encoding="utf-8")
    return code


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
