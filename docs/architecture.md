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
- **web** (`web/`): a tiny stdlib HTTP server (`python3 -m web`, package `web/web/`): `GET /health` -> `200 {"status": "ok"}`, other paths `404`, other methods `405`, all JSON; binds `HOST` (default `127.0.0.1`) on `PORT` (default 8000). No state. Tests in `web/tests/` (pytest, installed in `web/.d/Dockerfile`) run via `.d/bin/cli verify`.

## Company
- **Team Lead** (`.company/team_lead.py`): the loop. See `.company/README.md`.
- **Merge gate** (`.company/gate.py`, `.company/gate.json`): plain-code checks on the reviewed commit.
