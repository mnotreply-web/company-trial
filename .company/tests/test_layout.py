"""The company is one self-contained folder (.company/): no repo-specific defaults, runs from the repo root
wherever it was started (one instance per repo: test_liveness.py).
Run: python3 -m unittest discover -s .company/tests"""
import importlib.util, os, re, shutil, subprocess, sys, tempfile, types, unittest

os.environ.setdefault("GH_TOKEN", "test-token")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import team_lead

COMPANY_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
# watcher.py on main just before this move (#104): the code still running when the move is merged
OLD_MAIN = "c59d0f9"
REPO_NAMES = ("hello-" + "micro-vm", "mnot" + "reply")    # this repo; spelled in parts so this file doesn't name it


def git(cwd, *a):
    return subprocess.run(["git"] + list(a), cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def temp_repo(test, origin="https://github.com/acme/widgets.git"):
    """A fresh git repo with a copy of .company/team_lead.py in it."""
    root = os.path.realpath(tempfile.mkdtemp())
    test.addCleanup(shutil.rmtree, root, True)
    git(root, "init", "-q", "-b", "main")
    if origin: git(root, "remote", "add", "origin", origin)
    os.makedirs(os.path.join(root, ".company"))
    shutil.copy(os.path.join(COMPANY_DIR, "team_lead.py"), os.path.join(root, ".company"))
    return root


def probe(cwd, folder, mailbox_repo=None):
    """Import <folder>/team_lead.py in a fresh interpreter started in `cwd`; return its ROOT and REPO."""
    env = {k: v for k, v in os.environ.items() if k != "MAILBOX_REPO"}
    if mailbox_repo: env["MAILBOX_REPO"] = mailbox_repo
    p = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); import team_lead as t; print(t.ROOT); print(t.REPO)",
                        folder], cwd=cwd, env=env, capture_output=True, text=True)
    if p.returncode: raise AssertionError(p.stderr)
    return p.stdout.splitlines()


class RepoFromOrigin(unittest.TestCase):
    def test_parses_github_remote_urls(self):
        for url in ("https://github.com/acme/widgets.git", "https://github.com/acme/widgets",
                    "https://x-access-token:secret@github.com/acme/widgets.git",
                    "git@github.com:acme/widgets.git", "ssh://git@github.com/acme/widgets/"):
            self.assertEqual(team_lead.repo_from_url(url), "acme/widgets", url)

    def test_not_github_gives_none(self):
        for url in ("", "https://gitlab.com/acme/widgets.git", "/tmp/local/repo"):
            self.assertIsNone(team_lead.repo_from_url(url), url)

    def test_repo_comes_from_origin_without_mailbox_repo(self):
        root = temp_repo(self)
        f = os.path.join(root, ".company")
        self.assertEqual(probe(f, f), [root, "acme/widgets"])

    def test_mailbox_repo_wins(self):
        root = temp_repo(self)
        f = os.path.join(root, ".company")
        self.assertEqual(probe(f, f, mailbox_repo="o/r")[1], "o/r")

    def test_no_repo_refuses_to_start(self):
        root = temp_repo(self, origin=None)
        env = {k: v for k, v in os.environ.items() if k != "MAILBOX_REPO"}
        p = subprocess.run([sys.executable, "-u", "team_lead.py"], cwd=os.path.join(root, ".company"),
                           env=env, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("MAILBOX_REPO", p.stderr)

    def test_no_repo_specific_default_in_the_code(self):
        src = open(os.path.join(COMPANY_DIR, "team_lead.py")).read()
        for name in REPO_NAMES: self.assertNotIn(name, src)


class RunsFromRepoRoot(unittest.TestCase):
    def test_root_is_the_repo_top_when_started_inside_company(self):
        root = temp_repo(self)
        f = os.path.join(root, ".company")
        self.assertEqual(probe(f, f)[0], root)
        os.makedirs(os.path.join(root, "proj", "sub"))
        self.assertEqual(probe(os.path.join(root, "proj", "sub"), f)[0], root)

    def test_this_checkout_from_inside_company(self):
        self.assertEqual(probe(COMPANY_DIR, COMPANY_DIR)[0], git(COMPANY_DIR, "rev-parse", "--show-toplevel"))

    def test_sync_main_runs_git_at_the_root(self):
        seen = []
        orig = team_lead.subprocess.run
        team_lead.subprocess.run = lambda cmd, **kw: seen.append(kw.get("cwd")) or types.SimpleNamespace(returncode=0, stderr="")
        self.addCleanup(setattr, team_lead.subprocess, "run", orig)
        team_lead.sync_main()
        self.assertEqual(seen, [team_lead.ROOT])

    def test_hashes_read_the_company_files(self):
        self.assertEqual(team_lead.HERE, COMPANY_DIR)
        with open(os.path.join(COMPANY_DIR, "team_lead.py"), "rb") as f:
            import hashlib
            self.assertEqual(team_lead.file_hash(), hashlib.sha256(f.read()).hexdigest())


PROJECT = "hello" + "-python"          # spelled in two parts so this file doesn't name it either

OLD_NAME = re.compile("fac" + "tory", re.I)        # the folder's old name; spelled in parts so this file passes too
FOUNDER = re.compile(r"\b" + "M" + r"ax\b")       # the Founder's name; spelled in parts so this file passes too


class SelfContained(unittest.TestCase):
    """Copying .company/ into any repo must be all it takes: no project, repo or person in it."""
    def company_files(self):
        for root, dirs, files in os.walk(COMPANY_DIR):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for f in files:
                with open(os.path.join(root, f), errors="replace") as fh: yield os.path.join(root, f), fh.read()

    def test_no_project_names_inside_the_company(self):
        for path, text in self.company_files(): self.assertFalse(PROJECT in text, path)

    def test_no_repo_names_inside_the_company(self):
        for path, text in self.company_files():
            for name in REPO_NAMES: self.assertNotIn(name, text, path)

    def test_founder_is_not_named_inside_the_company(self):
        for path, text in self.company_files(): self.assertIsNone(FOUNDER.search(text), path)

    def test_folder_is_named_company(self):
        self.assertEqual(os.path.basename(COMPANY_DIR), ".company")

    def test_old_name_only_in_the_changelog_line(self):
        hits = [(os.path.relpath(path, COMPANY_DIR), line) for path, text in self.company_files()
                for line in text.splitlines() if OLD_NAME.search(line)]
        self.assertEqual(len(hits), 1, hits)
        self.assertEqual(hits[0][0], "README.md")
        self.assertIn("renamed from `." + "fac" + "tory/`", hits[0][1])

    def test_pattern_catches_the_name_but_not_max_rounds(self):
        self.assertTrue(FOUNDER.search("Ready for " + "M" + "ax."))
        self.assertIsNone(FOUNDER.search("MAX_ROUNDS max_rounds Maximum"))


@unittest.skipUnless(subprocess.run(["git", "cat-file", "-e", OLD_MAIN + ":watcher.py"], cwd=COMPANY_DIR,
                                    capture_output=True).returncode == 0, "old main not in this repo's history")
class OldCodeMeetsNewTree(unittest.TestCase):
    """Why the Founder restarts the Team Lead by hand after this move: the running process is main's watcher.py.
    Its next maybe_reload (after any sync pulls the move) looks for watcher.py next to itself, finds it gone and
    raises FileNotFoundError. It never runs the new code, never runs checks and opens no issue: the exception
    leaves job()/the idle loop and the process exits with a traceback. The new code never takes over by itself."""
    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.root, True)
        path = os.path.join(self.root, "watcher.py")
        with open(path, "w") as f: f.write(git(COMPANY_DIR, "show", OLD_MAIN + ":watcher.py"))
        spec = importlib.util.spec_from_file_location("watcher_on_main", path)
        self.old = importlib.util.module_from_spec(spec); spec.loader.exec_module(self.old)
        # the merge lands: watcher.py and tests/ are gone, .company/ is there
        os.remove(path)
        shutil.copytree(COMPANY_DIR, os.path.join(self.root, ".company"), ignore=shutil.ignore_patterns("__pycache__"))
        self.execs, self.ran, self.opened = [], [], []
        self.old.os.execv = lambda exe, args: self.execs.append(args)
        self.addCleanup(setattr, self.old.os, "execv", os.execv)
        self.old.subprocess = types.SimpleNamespace(run=lambda cmd, **kw: self.ran.append(cmd), **{
            k: getattr(subprocess, k) for k in ("PIPE", "Popen", "TimeoutExpired")})
        self.old.api = lambda path, method="GET", data=None: self.opened.append((path, method, data)) or (201, {"number": 1})

    def test_reload_fails_safe_and_process_must_be_restarted(self):
        with self.assertRaises(FileNotFoundError): self.old.maybe_reload()
        self.assertEqual((self.execs, self.ran, self.opened), ([], [], []))

    def test_the_error_escapes_the_job_so_the_old_process_stops(self):
        done = []
        with self.assertRaises(FileNotFoundError): self.old.job(lambda: done.append(1))
        self.assertEqual(done, [1])                     # the job itself finished and answered first
        self.assertEqual((self.execs, self.opened), ([], []))


if __name__ == "__main__":
    unittest.main()
