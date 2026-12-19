# Architecture map

The one page the Founder keeps in their head: parts, data flows and where state lives, not code. **Any PR that changes the structure updates this page in the same PR**; `.factory/tools/map-check.sh` enforces it.

```mermaid
flowchart LR
    F(["Founder"])
    subgraph GH["GitHub (memory of the factory)"]
        issues["Issues: jobs, CTO log, lessons inbox"]
        prs["PRs: the loop (review, security, gate)"]
    end
    cto["CTO: cloud Claude, files jobs, merges"]
    subgraph M["Founder's machine"]
        tl[".factory/team_lead.py: polls, runs Engineers, merge gate"]
    end
    F --> cto --> issues --> tl --> prs --> F
```

## Projects
(one line per project: what it is, where its state lives)

## Factory
- **Team Lead** (`.factory/team_lead.py`): the loop. See `.factory/README.md`.
- **Merge gate** (`.factory/gate.py`, `.factory/gate.json`): plain-code checks on the reviewed commit.
