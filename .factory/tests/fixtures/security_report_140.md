# Security review: no high-confidence vulnerabilities found

None of the changes in this branch (commits `4928e02..e2d92cc`) reached the reporting bar of 8/10 confidence. The review found only two candidates, both scored 1–2/10, so I skipped the false-positive filtering step.

## What was reviewed

- **`.factory/gate.py`**
  - **Projects under `.factory/` are no longer verified as projects.** This does not let a PR get past the gate:
    - Any change under `.factory/` already triggers the factory unit tests and the test-count check.
    - The template `.d/bin/cli` matches the gate-file rule `(^|/)\.d/bin/`, so changing it needs the Founder's approval.
    - `lost_clis` still compares the main branch against the PR for real projects.
  - **The gate now decides whether a project uses Docker by reading the PR's own files.** A PR could delete `.d/compose.yaml` or `.d/Dockerfile` so the gate skips Docker cleanup. The worst result is leftover containers, which is a resource leak and out of scope. The pass/fail verdict still comes from `verify`.
  - **The gate already ran the PR's own code before this change.** It still does so with `clean_env()`, which removes `GH_TOKEN` and any variables named like `*TOKEN*`, `*KEY*` or `*SECRET*`. The task name is checked against `^[a-z0-9][a-z0-9_-]*$` and is set by the gate itself.
- **`.factory/tools/map-check.sh`** now skips `.factory-map` files inside `.factory/`. The gate runs main's copy of this script, and the script is itself a gate file, so a PR can't weaken the check without the Founder's approval.
- **`.factory/tools/init.py`** is a setup tool the Founder runs locally, so all its inputs are trusted: command-line flags, environment variables, the `origin` remote and the local filesystem.
  - `GH_TOKEN` is only sent as a Bearer header to `https://api.github.com`. It is never logged or written to a file.
  - Template formatting substitutes project names as values, so it can't be used for format-string injection.
  - `--project` resolves the full path and refuses targets outside the repo or inside `.git`, `.factory` or `.a`.
- **`.factory/team_lead.py`** only changes wording (the Founder's name becomes "the Founder"). No logic changed.
- **Tests and documentation** are excluded by the review rules.

## Findings

None.
