# Repo metadata sync

`repos.json` holds the description and topics of each of my own repositories. `apply_repo_meta.py` makes GitHub match that file.

```bash
python scripts/apply_repo_meta.py            # preview, changes nothing
python scripts/apply_repo_meta.py --apply    # write to GitHub
python -m unittest discover -s tests         # tests
```

- Needs the GitHub CLI (`gh`) logged in. Uses the Python standard library only, no install step.
- Safe to re-run: repositories that already match are skipped.
- Each run writes a log to `logs/` (not committed).
- New project: add an entry to `repos.json`, preview, then apply.

# Clean public snapshot

`export_clean_snapshot.py` copies a private checkout into a folder for public release: it drops the paths listed in a manifest (`exports/<name>.json`), rewrites internal addresses, lays the overlay folder (`exports/<name>/`: README, `.gitignore`, example configs) on top, then scans the result. It exits with 1 if any of these remain: credentials inside URLs, JWT-like tokens, private IP addresses, images, model or binary files, or a pattern from `exports/<name>.private.txt` (colleagues' names; git-ignored, kept on this machine only).

```bash
# Attendance-AI-DeepStream (source: Attendance-AI, branch dev_ds_3)
git clone --depth 1 --branch dev_ds_3 https://github.com/NhanNHSE/Attendance-AI.git <tmp>/src
git clone https://github.com/NhanNHSE/Attendance-AI-DeepStream.git <tmp>/out
python scripts/export_clean_snapshot.py exports/attendance-ai-deepstream.json --src <tmp>/src --out <tmp>/out --replace
# review `git -C <tmp>/out diff`, then commit and push
python scripts/export_clean_snapshot.py exports/attendance-ai-deepstream.json --check <folder>   # scan only
```

Logs go to `logs/export-<timestamp>.log`; findings name the file, line and rule, never the matched text.
