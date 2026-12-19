"""The merge gate: plain code, no model. After a review PASS the Team Lead runs it on the PR's pinned head SHA;
readiness then depends on checks no model writes or judges. Rules: .factory/README.md ("The merge gate").

The Team Lead loads this file (and gate.json, tools/) from its own clean `main` checkout, never from the PR,
and only points it at the PR's SHA. Stdlib only.
"""
import json, os, re, shlex, shutil, signal, subprocess, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))       # the factory folder this gate was loaded from (main's)
CONFIG = os.path.join(HERE, "gate.json")
LIMIT = int(os.environ.get("GATE_TIMEOUT_SECONDS", "1800"))   # the whole gate; a timeout is a gate FAIL
CLEANUP_LIMIT = 600                                     # each cleanup command (cleanup runs after a timeout too)
POLL = 30                                               # seconds between stop/heartbeat ticks of a command
KILL_GRACE = 10
TAIL = 40                                               # output lines shown for a failing command
APPROVAL = "Gate changed: needs Founder approval"
# gate files: a PR touching one ends for-human with APPROVAL, and the CTO never merges it. team_lead.py is one:
# it decides whether the gate runs at all (merge_gate, load_gate)
GATE_FILES = re.compile(r"^\.factory/(gate\.(py|json)|team_lead\.py)$|^\.factory/tools/|(^|/)\.d/bin/|(^|/)\.factory-map$|^\.github/")
SECRET = re.compile(r"TOKEN|KEY|SECRET", re.I)
# git config passed in the environment: dropping GIT_CONFIG_KEY_<n> (it says KEY) but keeping GIT_CONFIG_COUNT makes
# every git command fail, and its values can carry credentials (http.extraheader); the gate's git is all local
GIT_ENV_CONFIG = re.compile(r"^GIT_CONFIG_(COUNT|PARAMETERS|KEY_\d+|VALUE_\d+)$")
KEYS = ("project", "factory", "always")
# How many tests a tree's .factory/tests has (loaded, not run), with main's unittest loader: run with cwd = main's
# checkout for main's count and cwd = the PR's worktree for the PR's. The number goes to a file (argv[2]), never
# parsed from output: a test module of the PR can print anything, e.g. a fake "Ran 999 tests".
COUNT = ("import sys, unittest; n = unittest.defaultTestLoader.discover(sys.argv[1]).countTestCases(); "
         "f = open(sys.argv[2], 'w'); f.write(str(n)); f.close()")

PASS, FAIL, COULD_NOT_RUN, STOPPED = "PASS", "FAIL", "COULD_NOT_RUN", "STOPPED"


class CouldNotRun(Exception):
    """The gate could not start a check (fetch, worktree, docker): not a verdict on the PR."""

class Expired(Exception):
    """A command hit the gate's time limit; its whole process group has been killed."""
    def __init__(self, out=""): self.out = out

class Stopped(Exception):
    """`stop` was requested while a command ran; its process group has been killed."""

class CheckFailed(Exception):
    def __init__(self, cmd, rc, out, why=""):
        self.cmd, self.rc, self.out, self.why = cmd, rc, out, why
        super().__init__("%s -> %s" % (cmd, why or "exit %s" % rc))


class Result:
    def __init__(self, sha):
        self.sha, self.verdict, self.why = sha, None, ""
        self.steps = []          # (command label, exit code) in the order they ran
        self.failed = None       # CheckFailed for a FAIL
        self.gate_files = []     # gate files the PR touches
        self.notes = []          # cleanup problems (never change the verdict)

    def approval(self):
        return ("\n\n" + APPROVAL + " (" + ", ".join(self.gate_files[:10]) + ")") if self.gate_files else ""

    def text(self):
        """The gate comment for this result (the Team Lead adds REVIEW_MARK to a FAIL)."""
        notes = ("\n\n" + "\n".join("note: " + n for n in self.notes)) if self.notes else ""
        steps = "\n".join("$ %s -> exit %s" % s for s in self.steps)
        if self.verdict == PASS:
            return "team-lead: gate PASS %s\n```\n%s\n```%s%s" % (self.sha, steps, notes, self.approval())
        if self.verdict == FAIL:
            f = self.failed
            tail = "\n".join((f.out or "").rstrip().splitlines()[-TAIL:])
            return ("FAIL\nteam-lead: gate %s\nfailed: `%s` (%s)\n```\n%s\n```%s"
                    % (self.sha, f.cmd, f.why or "exit %s" % f.rc, tail, notes))
        if self.verdict == STOPPED:
            return "team-lead: gate stopped on request at %s%s%s" % (self.sha, notes, self.approval())
        return "team-lead: gate could not run at %s: %s%s%s" % (self.sha, self.why, notes, self.approval())


def clean_env(env=None):
    """The environment every gate subprocess gets: no GH_TOKEN, nothing named like a TOKEN, KEY or SECRET, and no
    git config passed in the environment."""
    return {k: v for k, v in (os.environ if env is None else env).items()
            if k != "GH_TOKEN" and not SECRET.search(k) and not GIT_ENV_CONFIG.match(k)}


def is_gate_file(path): return bool(GATE_FILES.search(path))


def load_config(path=CONFIG):
    """gate.json: {"project": [argv...], "factory": [argv...], "always": [argv...]}, each argv a non-empty list of
    strings (no shell). Raises ValueError if the file is anything else."""
    with open(path) as f: cfg = json.load(f)
    if not isinstance(cfg, dict) or set(cfg) != set(KEYS):
        raise ValueError("gate.json must have exactly the keys %s" % ", ".join(KEYS))
    for k in KEYS:
        if not isinstance(cfg[k], list) or not all(
                isinstance(a, list) and a and all(isinstance(s, str) and s for s in a) for a in cfg[k]):
            raise ValueError("gate.json %r must be a list of argv lists of non-empty strings" % k)
    return cfg


def kill_group(proc):
    """SIGKILL the command's whole process group, then wait at most KILL_GRACE for its pipe."""
    try: os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError): pass
    try: proc.kill()
    except (ProcessLookupError, OSError): pass
    try: return proc.communicate(timeout=KILL_GRACE)[0] or ""
    except subprocess.TimeoutExpired:
        try: proc.stdout and proc.stdout.close()
        except OSError: pass
        proc.wait(timeout=KILL_GRACE)
        return ""


def run_cmd(argv, cwd, env, timeout, tick=None, kill=None):
    """Run argv (no shell) in its own process group; returns (exit code, stdout+stderr). Every POLL seconds calls
    tick() (heartbeat + stop check): True = stop. At `timeout` seconds raises Expired, on stop Stopped; both kill
    the whole group first."""
    kill = kill or kill_group
    if timeout <= 0: raise Expired("")
    # PWD = the logical cwd, as after `cd`: .a/<task> is a symlink, and a project CLI decides from $PWD whether it
    # runs in a task worktree (own compose project) or the main checkout. An inherited PWD made bash fall back to
    # the physical path, so verify and cleanup-hard acted on the main checkout's compose project.
    if cwd: env = dict(env, PWD=os.path.abspath(cwd))
    try:
        proc = subprocess.Popen(argv, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, text=True, start_new_session=True)
    except OSError as e:
        return 127, "%s: %s" % (argv[0], e)
    end = time.monotonic() + timeout
    while True:
        try:
            out, _ = proc.communicate(timeout=max(0.05, min(POLL, end - time.monotonic())))
            return proc.returncode, out or ""
        except subprocess.TimeoutExpired:
            if time.monotonic() >= end:
                out = kill(proc); raise Expired(out if isinstance(out, str) else "")
            if tick and tick():
                kill(proc); raise Stopped()


def label(argv, cwd, root):
    where = os.path.relpath(cwd, root)
    where = "<pr worktree>" if where.startswith("..") else ("" if where == "." else where)
    return ("%s$ " % where if where else "") + " ".join(shlex.quote(a) for a in argv)


def paths(out):
    """Paths from `git ... -z` output (NUL-separated, so names with spaces or newlines stay whole)."""
    return [p for p in out.split("\0") if p]


def cli_homes(tree):
    """Project folders: those with `.d/bin/cli`. Nothing under .factory/ is a project (a template there has a cli
    too); the company's own tree is covered by the factory step."""
    return {os.path.dirname(os.path.dirname(os.path.dirname(p))) for p in tree
            if (p == ".d/bin/cli" or p.endswith("/.d/bin/cli")) and not p.startswith(".factory/")}


# Compose's own default file names (compose-go cli/options.go DefaultFileNames, in its order) plus Dockerfile.
DOCKER_FILES = ("compose.yaml", "compose.yml", "docker-compose.yml", "docker-compose.yaml", "Dockerfile")


def uses_docker(project, tree):
    """A project uses Docker if it has any of DOCKER_FILES under `.d/` in `tree` (the paths at the PR's SHA).
    Only then does the gate need `docker info` and the `docker compose ... down` fallback cleanup."""
    pre = project + "/" if project else ""
    return any(pre + ".d/" + f in tree for f in DOCKER_FILES)


def lost_clis(main, tree):
    """Projects whose `.d/bin/cli` is on main but not in the PR's tree while the project folder still has files there
    (a moved or deleted cli would skip that project's verify). A project deleted as a whole is not listed."""
    have = cli_homes(tree)
    lost = []
    for h in sorted(cli_homes(main) - have):
        pre = h + "/" if h else ""
        if any(p.startswith(pre) for p in tree): lost.append(pre + ".d/bin/cli")
    return lost


def touched_projects(files, tree):
    """Projects to verify: for each changed path, the nearest folder that has `.d/bin/cli` in the PR's tree
    (`tree` = every file path at that SHA). A deleted project has no cli there, so it is skipped."""
    homes = cli_homes(tree)
    out = set()
    for f in files:
        d = os.path.dirname(f)
        while True:
            if d in homes: out.add(d); break
            if not d: break
            d = os.path.dirname(d)
    return sorted(out)


class Gate:
    """One gate run on PR `pr` at `sha`. Every command goes through run_cmd with clean_env()."""
    def __init__(self, root, pr, sha, base="origin/main", tick=None, kill=None, limit=None, config=CONFIG):
        self.root, self.pr, self.sha, self.base, self.tick, self.kill = root, pr, sha, base, tick, kill
        self.config, self.env = config, clean_env()
        self.task = "gate-%d-%s" % (pr, sha[:8])
        self.limit = LIMIT if limit is None else limit
        self.deadline = time.monotonic() + self.limit
        self.res = Result(sha)
        self.docker = set()      # touched projects that use Docker (docker info, compose fallback cleanup)

    def sub(self, a):
        return a.replace("{factory}", HERE).replace("{base}", self.base).replace("{sha}", self.sha)

    def call(self, argv, cwd, cleanup=False):
        """(rc, out). Checks share the gate's deadline and the stop tick; cleanup commands get CLEANUP_LIMIT each."""
        if cleanup:
            try: return run_cmd(argv, cwd, self.env, CLEANUP_LIMIT, None, self.kill)
            except Expired as e: return 124, "timed out after %ds\n%s" % (CLEANUP_LIMIT, e.out)
        return run_cmd(argv, cwd, self.env, self.deadline - time.monotonic(), self.tick, self.kill)

    def prep(self, argv, cwd, what):
        """A setup step the gate itself needs (git, docker): a failure means the gate could not run."""
        try: rc, out = self.call(argv, cwd)
        except Expired as e:                           # a timeout is a gate FAIL, wherever it happens
            raise CheckFailed(label(argv, cwd, self.root), None, e.out, "timed out: gate limit %d min" % (self.limit // 60))
        if rc: raise CouldNotRun("%s failed (exit %d): %s" % (what, rc, out.strip()[-500:]))
        return out

    def check(self, argv, cwd):
        """A check on the PR: a non-zero exit or the time limit is a gate FAIL."""
        name = label(argv, cwd, self.root)
        try: rc, out = self.call(argv, cwd)
        except Expired as e:
            self.res.steps.append((name, "timeout"))
            raise CheckFailed(name, None, e.out, "timed out: gate limit %d min" % (self.limit // 60))
        self.res.steps.append((name, rc))
        if rc: raise CheckFailed(name, rc, out)
        return out

    def run(self):
        r = self.res
        try:
            try: cfg = load_config(self.config)
            except (OSError, ValueError) as e:
                raise CheckFailed("load gate.json", None, str(e), "invalid gate.json")
            # --no-renames: a moved file is listed under its old path too (a moved gate file or cli is still seen)
            files = paths(self.prep(["git", "diff", "--no-renames", "-z", "--name-only", "%s...%s" % (self.base, self.sha)],
                                    self.root, "git diff"))
            r.gate_files = [f for f in files if is_gate_file(f)]
            tree = paths(self.prep(["git", "ls-tree", "-r", "-z", "--name-only", self.sha], self.root, "git ls-tree"))
            main = paths(self.prep(["git", "ls-tree", "-r", "-z", "--name-only", self.base], self.root, "git ls-tree base"))
            lost = lost_clis(main, tree)
            if lost:
                raise CheckFailed("project cli check", None, "\n".join(lost),
                                  "a project's .d/bin/cli is on main but not at the PR's commit")
            projects = touched_projects(files, tree)
            on_main = cli_homes(main)
            self.docker = {p for p in projects if uses_docker(p, set(tree))}
            if self.docker: self.prep(["docker", "info"], self.root, "docker info")
            for p in projects: self.project(p, cfg["project"], p not in on_main)
            self.repo_checks(cfg, any(f.startswith(".factory/") for f in files))
            r.verdict = PASS
        except CheckFailed as e: r.verdict, r.failed = FAIL, e
        except CouldNotRun as e: r.verdict, r.why = COULD_NOT_RUN, str(e)
        except Stopped: r.verdict = STOPPED
        return r

    def project(self, p, cmds, new=False):
        """agent-task gate-<N>-<sha8> from the project in the main checkout, then each project command (.d/bin/cli
        <cmd>) in .a/<task>; the worktree, its containers/images/volumes (Docker projects) and the branch are always
        removed. A new project (its cli is not on main) runs agent-task with the cli from a detached worktree at the
        SHA: the same trust as verify, which already runs the PR's code, with the same clean_env()."""
        tmp = None
        if new:
            tmp = tempfile.mkdtemp(prefix=self.task + "-new-")
            os.rmdir(tmp)                              # git worktree add creates it
        try:
            if tmp: self.prep(["git", "worktree", "add", "--detach", tmp, self.sha], self.root, "git worktree add")
            home = os.path.join(tmp or self.root, p)
            if not os.path.isfile(os.path.join(home, ".d", "bin", "cli")):
                raise CouldNotRun("project %s has no .d/bin/cli in %s" % (p or ".", "the SHA's worktree" if tmp else
                                                                        "the main checkout (not synced?)"))
            self.prep(["git", "branch", "-f", self.task, self.sha], self.root, "git branch %s" % self.task)
            try:
                self.check([".d/bin/cli", "agent-task", self.task], home)
                wt = os.path.join(home, ".a", self.task)
                for c in cmds: self.check([".d/bin/cli"] + [self.sub(a) for a in c], wt)
            finally:
                self.clean_project(p, home)
        finally:
            if tmp:
                self.call(["git", "worktree", "remove", "--force", tmp], self.root, cleanup=True)
                self.call(["git", "worktree", "prune"], self.root, cleanup=True)
                shutil.rmtree(tmp, ignore_errors=True)

    def clean_project(self, p, home):
        wt = os.path.join(home, ".a", self.task)
        ok = False
        if os.path.isdir(wt):
            rc, out = self.call([".d/bin/cli", "cleanup-hard"], wt, cleanup=True)
            ok = rc == 0
            if not ok: self.res.notes.append("cleanup-hard failed (exit %s), removed by hand: %s" % (rc, out.strip()[-200:]))
        if not ok:
            top = os.path.join(home, ".a", ".wt", self.task) if p else wt
            if p in self.docker:
                self.call(["docker", "compose", "-p", "%s-%s" % (os.path.basename(home), self.task), "down", "--rmi",
                           "all", "--volumes"], self.root, cleanup=True)
            self.call(["git", "worktree", "remove", "--force", top], self.root, cleanup=True)
            self.call(["git", "worktree", "prune"], self.root, cleanup=True)
            if os.path.islink(wt): os.unlink(wt)
        rc, out = self.call(["git", "branch", "-D", self.task], self.root, cleanup=True)
        if rc: self.res.notes.append("git branch -D %s failed: %s" % (self.task, out.strip()[-200:]))

    def count_tests(self, cwd, start, main=False):
        """Test cases under `start` in the tree at `cwd`, counted by main's loader (COUNT) and read from a file the
        count writes, not from output. The PR's count is a check (a failure is a gate FAIL; None if it wrote no
        number); main's is a setup step (a failure means the gate could not run)."""
        d = tempfile.mkdtemp(prefix=self.task + "-count-")
        try:
            out = os.path.join(d, "n")
            argv = ["python3", "-I", "-c", COUNT, start, out]
            if main: self.prep(argv, cwd, "counting main's tests")
            else: self.check(argv, cwd)
            try:
                with open(out) as f: n = f.read().strip()
            except OSError: n = ""
            if n.isdigit(): return int(n)
            if main: raise CouldNotRun("could not count main's tests: %r" % n[-200:])
            return None
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def repo_checks(self, cfg, factory_touched):
        """Non-project checks in a detached worktree at the SHA: the factory's tests (if .factory/ changed; fewer
        tests than main = FAIL), then the always-checks (map-check, main's copy via {factory})."""
        tmp = tempfile.mkdtemp(prefix=self.task + "-")
        os.rmdir(tmp)                                  # git worktree add creates it
        try:
            self.prep(["git", "worktree", "add", "--detach", tmp, self.sha], self.root, "git worktree add")
            if factory_touched:
                for c in cfg["factory"]: self.check([self.sub(a) for a in c], tmp)
                tests = os.path.join(os.path.basename(HERE), "tests")
                have = self.count_tests(tmp, tests)
                main = self.count_tests(self.root, tests, main=True)
                self.res.steps.append(("tests counted %s, main has %s" % (have, main),
                                       0 if have is not None and have >= main else 1))
                if have is None or have < main:
                    raise CheckFailed("unit test count", None, "the PR has %s tests, main has %d" % (have, main),
                                      "fewer tests than main")
            for c in cfg["always"]: self.check([self.sub(a) for a in c], tmp)
        finally:
            self.call(["git", "worktree", "remove", "--force", tmp], self.root, cleanup=True)
            self.call(["git", "worktree", "prune"], self.root, cleanup=True)
            shutil.rmtree(tmp, ignore_errors=True)


def run_gate(root, pr, sha, base="origin/main", tick=None, kill=None, limit=None, config=CONFIG):
    """Run the gate; returns a Result (verdict PASS, FAIL, COULD_NOT_RUN or STOPPED). Cleanup always runs."""
    return Gate(root, pr, sha, base, tick, kill, limit, config).run()


if __name__ == "__main__":       # a manual run, e.g. to time it: python3 .factory/gate.py <root> <pr> <sha> [base]
    import sys
    t0 = time.time()
    res = run_gate(sys.argv[1], int(sys.argv[2]), sys.argv[3], *(sys.argv[4:5] or []))
    print(res.text())
    print("gate time: %.0fs" % (time.time() - t0))
