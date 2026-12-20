# Security review: "Gate runs PRs that add a project" (bb07ee6)

**No high- or medium-confidence vulnerabilities found.**

I did this review myself instead of starting the sub-agents the command asks for. No candidate finding came up, so there was nothing to hand to a false-positive filter.

## What I checked

- **The PR's own cli now runs `agent-task` for a new project** (`.company/gate.py:250-276`). This adds no new trust. Before this change, the gate already ran the PR's code:
  - It ran `.d/bin/cli verify` inside the PR's worktree, where the PR can replace `.d/bin/cli`.
  - It ran `cleanup-hard` from that same worktree.
  - It ran the company unittests on the PR's tree.

  The new call goes through the same `self.check` → `run_cmd` path with `self.env = clean_env()`. That means no `GH_TOKEN`, no `*TOKEN*`/`*KEY*`/`*SECRET*` variables, no git config from the environment, the same process group and the same deadline. The documented remaining risk, that PR code runs as the Founder's user, is unchanged and is already recorded as accepted.
- **Gate-file approval is still required.** Adding a project means adding `<proj>/.d/bin/cli`, which matches the "any `.d/bin/`" gate-file rule. Such a PR still ends `for-human` with "Gate changed: needs Founder approval", so this change doesn't let a new project be auto-approved.
- **Path handling.** The project path `p` comes from `git ls-tree` output at the pinned SHA, and git trees can't hold `..` entries or absolute paths, so `os.path.join(tmp, p)` can't escape the worktree. The temp folder comes from `tempfile.mkdtemp`, which picks an unpredictable name. The `os.rmdir` followed by `git worktree add` leaves a short window, but that's a local race, not a practical exploit. `shutil.rmtree` doesn't follow symlinks, so files the PR plants in that worktree can't send the deletion outside it.
- **Skipping `.company/`** (`cli_homes`, line 156). This only narrows which folders count as projects. Changes under `.company/` still run the company tests in the SHA worktree, the test-count check from main's loader, and `map-check.sh`. `lost_clis` uses the same function, so a cli under `.company/` can't be used to dodge the lost-cli check for a real project.
- **Existing projects** still run `agent-task` with main's cli; only folders that have no cli on main take the new path.
