# Security review: commit c3f7e82, "Security review as its own loop step (#132)"

No high-confidence vulnerabilities found.

The review flagged one possible issue. The false-positive check rated it 2/10, so it falls below the 8/10 bar and is left out. It is in `security_verdict` (`.factory/team_lead.py:297`, `:359-365`). If a report has a `# Vuln` heading but writes the severity line in another style, for example `* **Severity:** High`, the step returns PASS. It was dropped as a vulnerability for three reasons:
- `/security-review` requires the exact `* Severity:` format.
- An attacker who could change the model's output could just as easily make it report no findings, so a stricter parser would not stop them.
- Only the Founder merges.

As a hardening step, the parser could return "did not run" when a `# Vuln` block has no severity line it can read.

Checked and found safe:
- **Forging Team Lead state:** engineer answers starting with `team-lead:` get the `(engineer)` prefix. State is read only from the Team Lead's own comments.
- **SHA mismatch:** the reviewed SHA must be 40 hex characters and must equal the PR head both before and after the review run. The gate receives that same SHA.
- **Command injection and path traversal:** every subprocess call takes an argument list, the PR number is an int, the SHA is checked against a regex, and the worktree path comes from `mkdtemp`.
- **Secrets and settings in the PR worktree:** the review runs with a clean environment that has no `GH_TOKEN`. `--setting-sources user` keeps the PR's `.claude/settings.json` and hooks from loading.

One thing noted but not counted as a new vulnerability: the commit says the review uses "read-only tools", but that isn't quite true. The allowed `git log`, `git diff` and `git show` commands accept `--output=<file>`, so they can write files. The existing review job already runs with every tool allowed, so this adds no new exposure. Blocking `--output` would make the claim accurate.

