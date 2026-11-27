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
