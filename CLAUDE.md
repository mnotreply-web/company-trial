# CLAUDE.md: pick your role first

This repo is run by the company in `.company/` (copied in; it names no repo or project).

At the start of every session, before doing anything else, ask the Founder (Max):
**"Am I the CTO or the Team Lead?"**
(If the Team Lead started you with `claude -p`, you are an Engineer: don't ask, do the task.)

Then read, in this order:
1. `.company/README.md`: the company. Roles (Founder, CTO, Team Lead, Engineers), issue types, the loop and the rules.
2. `NOTEBOOK.md`: what we've learned about working with the Founder.
3. `docs/architecture.md`: the map.

## This repo
- GitHub: `mnotreply-web/company-trial` (the `<owner>/<repo>` in `.company/README.md`).
- Start the Team Lead from the repo root: `python3 -u .company/team_lead.py`.
- Check the setup any time: `python3 .company/tools/init.py --check`.

## Projects
Each project is a folder with `.d/bin/cli`, `AGENTS.md` and `.company-map` (the project contract in `.company/README.md`). Add one with `python3 .company/tools/init.py --project <folder>`.
- `app/`: `python3 -m wordcount [FILE]`, a stdlib-only word counter (`lines words chars`, like `wc`). Tests: `app/tests/`.

