# Security review: no high-confidence vulnerabilities found

Scope: the diff of this branch against `origin/HEAD`.

## Candidates dropped as false positives

- `a.py:2`: a command-line argument reaches `os.system`. Nothing passes it untrusted input, so it is 2/10, below the 8/10 bar.
