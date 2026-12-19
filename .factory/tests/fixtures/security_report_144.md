# Security Review: Team Lead run-time limits (`47d871b`..`ee39711`)

**Result: no high-confidence vulnerabilities found.**

I read the whole diff to `.factory/team_lead.py` myself. I didn't run the vulnerability sub-task or the false-positive filter: the code change is small and adds nothing that takes input, so there was nothing to pass to the filter.

## What the change does
- It adds `clocks()` and `RunClock`. Job time limits and heartbeats now count elapsed time with `time.monotonic()` instead of `time.time()`, so time the host spends asleep no longer counts against a job's limit.
- `RunClock.check_pause()` notices when the host was asleep. It prints one `!!` line and posts one fixed comment: `ASLEEP_TEXT + " ~%d min; not counted toward the limit."`. The only value it fills in is an integer the code calculates itself.
- `run_claude()` and `gate_tick()` now use `RunClock`. How they start the subprocess (`Popen` with a list of arguments, its own session, killing the whole process group) is unchanged.
- `pause_state()` now also skips `ASLEEP_TEXT` comments when it walks back through comments. It still only reads comments where `user.login == me()`, so another user can't post a fake "host was asleep" comment to change the pause count.
- `TaskTimedOut` and the heartbeat messages only have reworded text.

## Why nothing was flagged
- **No new input reaches anything risky.** The new code doesn't build commands, file paths, queries or templates, and doesn't deserialize anything. The comment it posts is a fixed string plus integers.
- **Authorization:** the stop check (`stop_requested`) and the filter on the bot's own comments work as before.
- **Timeout:** the limit is still enforced. `communicate(timeout=...)` is capped at `POLL_CHILD`, so a job is still killed at `TIMEOUT`, measured in run time. A host sleep no longer counts toward it.
- The other changed files are tests and Markdown docs, which are out of scope.
