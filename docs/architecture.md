# Architecture map

The one page the Founder keeps in their head: parts, data flows and where state lives, not code. **Any PR that changes the structure updates this page in the same PR**; `.company/tools/map-check.sh` enforces it.

```mermaid
flowchart LR
    F(["Founder"])
    subgraph GH["GitHub (memory of the company)"]
        issues["Issues: jobs, CTO log, lessons inbox"]
        prs["PRs: the loop (review, security, gate)"]
    end
    cto["CTO: cloud Claude, files jobs, merges"]
    subgraph M["Founder's machine"]
        tl[".company/team_lead.py: polls, runs Engineers, merge gate"]
    end
    F --> cto --> issues --> tl --> prs --> F
```

## Projects
(one line per project: what it is, where its state lives)
- **app** (`app/`): `python3 -m wordcount [FILE]` prints `lines words chars` for a file or stdin (`-`/missing); stdlib-only Python, no state (reads input, prints to stdout). Code in `app/wordcount/`, `unittest` tests in `app/tests/`, run by `.d/bin/cli verify` (`TEST` in `app/.d/project.env`).

## Company
- **Team Lead** (`.company/team_lead.py`): the loop. See `.company/README.md`.
- **Merge gate** (`.company/gate.py`, `.company/gate.json`): plain-code checks on the reviewed commit.
