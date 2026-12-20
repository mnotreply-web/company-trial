# How to work on this project

- Why it works this way: the seven concepts in `.company/README.md` (whole environment in the project, one CLI, the CLI says what's next, disposable containers with kept state, parallel worktrees, done means proven, simple).
- Use `.d/bin/cli` from this folder for everything: `.d/bin/cli` lists the commands, `status` says what to run next. Everything runs in the dev container (`.d/Dockerfile`, `.d/compose.yaml`); only Docker is needed on the host.
- To work in parallel, run `.d/bin/cli agent-task <task>` from the main checkout and work in `.a/<task>`; `cleanup-hard` there when done (commit first). Don't use your tool's own worktree feature.
- Write the test first, then the code.
- Before saying a change is done: `.d/bin/cli verify` must end with `verify: PASS`.
- If the CLI is missing something you need, propose the command instead of working around it.
