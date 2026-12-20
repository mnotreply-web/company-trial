"""Plug-and-play install (.company/tools/init.py, .company/templates/): copying .company/ into a fresh repo, then
init.py, is all it takes. Real git in temp dirs, a local bare repo as origin, a fake GitHub API and a fake `docker`;
no network, no Docker (the template against real Docker: test_project_template.py).
Run: python3 -m unittest discover -s .company/tests"""
import importlib.util, io, os, shutil, stat, subprocess, sys, tempfile, unittest
from contextlib import redirect_stdout
from unittest import mock

COMPANY_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
LABELS = ("needs-review", "needs-rework", "needs-security", "round-1", "round-2", "round-3", "for-human", "cto-log",
          "lessons")


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod


init = load(os.path.join(COMPANY_DIR, "tools", "init.py"), "company_init")


def env(**kw):
    e = {k: v for k, v in os.environ.items() if k not in ("GH_TOKEN", "MAILBOX_REPO")}
    e.update(GIT_ENV); e.update(kw)
    return e


class Repo:
    """A fresh git repo with only a copy of .company/ in it (and a local bare repo as origin when asked)."""
    def __init__(self, test, origin=True):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="company-init-"))
        test.addCleanup(shutil.rmtree, self.root, True)
        self.repo = os.path.join(self.root, "repo")
        os.makedirs(self.repo)
        self.git("init", "-q", "-b", "main")
        if origin:
            self.bare = os.path.join(self.root, "origin.git")
            subprocess.run(["git", "init", "-q", "--bare", "-b", "main", self.bare], check=True)
            self.git("remote", "add", "origin", self.bare)
        shutil.copytree(COMPANY_DIR, os.path.join(self.repo, ".company"), ignore=shutil.ignore_patterns("__pycache__"))

    def git(self, *a, cwd=None):
        return subprocess.run(["git"] + list(a), cwd=cwd or self.repo, env=env(), capture_output=True, text=True,
                              check=True).stdout.strip()

    def path(self, *p): return os.path.join(self.repo, *p)

    def read(self, *p):
        with open(self.path(*p)) as f: return f.read()

    def write(self, rel, text):
        p = self.path(rel); os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f: f.write(text)

    def init(self, *args, cwd=None, **e):
        return subprocess.run([sys.executable, os.path.join(self.repo, ".company", "tools", "init.py"), *args],
                              cwd=cwd or self.repo, env=env(**e), capture_output=True, text=True, timeout=60)

    def cli(self, project, *args, cwd=None, **e):
        return subprocess.run([".d/bin/cli", *args], cwd=cwd or self.path(project), env=env(**e), capture_output=True,
                              text=True, timeout=120)

    def commit(self, msg):
        self.git("add", "-A"); self.git("commit", "-qm", msg)
        return self.git("rev-parse", "HEAD")


PASSING = "import unittest\n\nclass T(unittest.TestCase):\n    def test_ok(self): self.assertEqual(1 + 1, 2)\n"
FAILING = "import unittest\n\nclass U(unittest.TestCase):\n    def test_broken(self): self.assertEqual(1 + 1, 3)\n"


NODOCKER = os.path.join(COMPANY_DIR, "tests", "fixtures", "nodocker-project")   # the old no-Docker template
TEMPLATE = os.path.join(COMPANY_DIR, "templates", "project")


def nodocker_project(r, project="app"):
    """A hand-written project with no Docker (its cli runs TEST on the host), copied into the repo."""
    shutil.copytree(NODOCKER, r.path(project))


def fake_docker(test, rc):
    """A PATH whose `docker` exits with rc (0: `docker info` works), ahead of the current PATH."""
    d = tempfile.mkdtemp(prefix="fakedocker-"); test.addCleanup(shutil.rmtree, d, True)
    with open(os.path.join(d, "docker"), "w") as f: f.write("#!/bin/sh\nexit %d\n" % rc)
    os.chmod(os.path.join(d, "docker"), 0o755)
    return d + os.pathsep + os.environ.get("PATH", "")


def template_files():
    return sorted(os.path.relpath(os.path.join(b, f), TEMPLATE) for b, _, fs in os.walk(TEMPLATE) for f in fs)


def set_test(r, project="app"):
    r.write(project + "/tests/test_app.py", PASSING)
    p = r.path(project, ".d", "project.env")
    with open(p) as f: text = f.read().replace("TEST='", "#TEST='", 1)
    with open(p, "w") as f: f.write(text + "TEST='python3 -m unittest discover -s tests'\n")


class LabelsMatchTeamLead(unittest.TestCase):
    """init.py creates exactly the labels the merged Team Lead and the README use, so they can't drift apart."""
    def used_by_team_lead(self):
        import ast
        path = os.path.join(COMPANY_DIR, "team_lead.py")
        tree = ast.parse(open(path).read())
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) in ("label", "relabel"):
                for a in node.args[1:]:
                    if isinstance(a, ast.BinOp): a = a.left           # "round-%d" % rnd
                    if isinstance(a, ast.Constant) and isinstance(a.value, str): names.add(a.value)
            if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "TRIGGERS" for t in node.targets):
                names |= {e.value for e in node.value.elts}
            if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "MAX_ROUNDS" for t in node.targets):
                rounds = node.value.value
        rounds_fmt = {n for n in names if "%" in n}
        self.assertEqual(rounds_fmt, {"round-%d"}, "a new formatted label in team_lead.py: teach this test about it")
        return (names - rounds_fmt) | {"round-%d" % i for i in range(1, rounds + 1)}

    def test_loop_labels_match_team_lead(self):
        loop = set(init.LABELS) - set(init.ISSUES)            # cto-log and lessons are CTO labels, not loop labels
        self.assertEqual(loop, self.used_by_team_lead())

    def test_issue_labels_are_created(self):
        self.assertLessEqual(set(init.ISSUES), set(init.LABELS))

    def test_readme_label_list_matches(self):
        import re
        text = open(os.path.join(COMPANY_DIR, "README.md")).read()
        line = next(l for l in text.splitlines() if l.startswith("Labels keep their names"))
        named = set(re.findall(r"`([a-z][a-z0-9-]*)`", line))
        self.assertIn("round-N", line)
        self.assertEqual(named, {n for n in init.LABELS if not n.startswith("round-")})


class Setup(unittest.TestCase):
    def test_creates_root_files_and_gitignore(self):
        r = Repo(self)
        p = r.init("--no-github")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        for f in ("CLAUDE.md", "NOTEBOOK.md", "docs/architecture.md"): self.assertTrue(os.path.isfile(r.path(f)), f)
        claude = r.read("CLAUDE.md")
        self.assertIn(".company/README.md", claude)
        self.assertIn("Am I the CTO or the Team Lead?", claude)
        self.assertNotIn("{", claude)                       # every placeholder filled
        self.assertEqual(r.read(".gitignore").splitlines(), ["__pycache__/", ".a/"])
        self.assertIn("skipped", p.stdout)

    def test_founder_name_is_optional(self):
        r = Repo(self)
        r.init("--no-github", "--founder", "Ada")
        self.assertIn("the Founder (Ada)", r.read("CLAUDE.md"))

    def test_never_overwrites_and_is_idempotent(self):
        r = Repo(self)
        r.write("CLAUDE.md", "mine\n"); r.write("docs/architecture.md", "my map\n"); r.write(".gitignore", "node_modules")
        r.init("--no-github")
        self.assertEqual(r.read("CLAUDE.md"), "mine\n")
        self.assertEqual(r.read("docs/architecture.md"), "my map\n")
        self.assertEqual(r.read(".gitignore"), "node_modules\n__pycache__/\n.a/\n")
        before = {f: r.read(f) for f in ("CLAUDE.md", "NOTEBOOK.md", "docs/architecture.md", ".gitignore")}
        p = r.init("--no-github")
        self.assertEqual(p.returncode, 0)
        self.assertEqual({f: r.read(f) for f in before}, before)
        self.assertNotIn("created", p.stdout)

    def test_runs_from_a_subfolder_at_the_repo_root(self):
        r = Repo(self)
        os.makedirs(r.path("sub"))
        r.init("--no-github", cwd=r.path("sub"))
        self.assertTrue(os.path.isfile(r.path("CLAUDE.md")))
        self.assertFalse(os.path.exists(r.path("sub", "CLAUDE.md")))

    def test_without_token_github_is_skipped(self):
        r = Repo(self)
        p = r.init(MAILBOX_REPO="acme/widgets")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("GH_TOKEN not set", p.stdout)


class AddProject(unittest.TestCase):
    def test_project_from_the_template(self):
        r = Repo(self)
        p = r.init("--project", "app")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        files = template_files()
        for f in (".d/bin/cli", ".d/project.env", ".d/Dockerfile", ".d/compose.yaml", "AGENTS.md", ".company-map",
                  ".gitignore"):
            self.assertIn(f, files)
        for f in files: self.assertTrue(os.path.isfile(r.path("app", f)), f)
        self.assertTrue(os.stat(r.path("app", ".d", "bin", "cli")).st_mode & stat.S_IXUSR)
        env_file = r.read("app", ".d", "project.env")
        for k in ("TEST=", "LINT=", "BASE_IMAGE='python:3.12-slim'"): self.assertIn(k, env_file)
        self.assertNotIn("BUILD=", env_file)
        self.assertIn("first `implement:` issue can do these steps", p.stdout)

    def test_template_keeps_the_concepts(self):
        df = open(os.path.join(TEMPLATE, ".d", "Dockerfile")).read()
        self.assertLess(df.index("ARG BASE_IMAGE"), df.index("FROM "))
        self.assertNotIn("--platform", df)
        compose = open(os.path.join(TEMPLATE, ".d", "compose.yaml")).read()
        self.assertIn("image: localhost/${COMPOSE_PROJECT_NAME", compose)          # its own tag, never the base
        self.assertNotIn("image: ${BASE_IMAGE", compose)
        self.assertIn('user: "${CONTAINER_USER:?}"', compose)
        self.assertIn("BASE_IMAGE", compose[compose.index("args"):])
        self.assertIn("./mnt/state:/state", compose)
        self.assertNotIn("platform", compose)
        ignored = open(os.path.join(TEMPLATE, ".gitignore")).read().split()
        for g in (".a/", ".d/mnt/", ".d/tmp/"): self.assertIn(g, ignored)
        self.assertIn(".company/README.md", open(os.path.join(TEMPLATE, "AGENTS.md")).read())
        cli = open(os.path.join(TEMPLATE, ".d", "bin", "cli")).read()
        for v in ("COMPOSE_PROJECT_NAME", "BASE_IMAGE", "CONTAINER_USER"): self.assertRegex(cli, r"\nexport [^\n]*\b%s\b" % v)
        self.assertLessEqual(len(cli.splitlines()), 280)

    def test_cli_executable_even_if_the_copy_lost_the_bit(self):
        r = Repo(self)
        os.chmod(r.path(".company", "templates", "project", ".d", "bin", "cli"), 0o644)
        r.init("--project", "app")
        self.assertTrue(os.access(r.path("app", ".d", "bin", "cli"), os.X_OK))

    def test_never_overwrites_a_project_file(self):
        r = Repo(self)
        r.write("app/AGENTS.md", "mine\n")
        r.init("--project", "app")
        self.assertEqual(r.read("app", "AGENTS.md"), "mine\n")
        self.assertTrue(os.path.isfile(r.path("app", ".d", "bin", "cli")))

    def test_an_existing_project_is_refused(self):
        r = Repo(self)
        nodocker_project(r)
        p = r.init("--project", "app")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("already a project", p.stderr)
        self.assertNotIn("another project", p.stderr)          # the duplicate-name check skips the folder itself
        for f in (".d/Dockerfile", ".d/compose.yaml"): self.assertFalse(os.path.exists(r.path("app", f)), f)

    def test_project_outside_the_repo_is_refused(self):
        r = Repo(self)
        p = r.init("--project", "../elsewhere")
        self.assertNotEqual(p.returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(r.root, "elsewhere")))

    def test_bad_folder_names_are_refused(self):
        r = Repo(self)
        for bad in (".", "App", "my app", "a.b", "-x", "_x", "tools/My_App"):
            p = r.init("--project=" + bad)
            self.assertNotEqual(p.returncode, 0, bad)
            self.assertIn("refused", p.stderr, bad)
        self.assertFalse(os.path.exists(r.path(".d")))
        self.assertFalse(os.path.exists(r.path("tools")))

    def test_a_folder_name_another_project_uses_is_refused(self):
        r = Repo(self)
        self.assertEqual(r.init("--project", "web/app").returncode, 0)
        p = r.init("--project", "api/app")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("another project", p.stderr)
        self.assertIn("web/app", p.stderr)
        self.assertFalse(os.path.exists(r.path("api")))
        self.assertEqual(r.init("--project", "api/app2").returncode, 0)

    def test_unset_test_fails_verify_before_docker(self):
        r = Repo(self)
        r.init("--project", "app")
        p = r.cli("app", "verify", PATH=fake_docker(self, 1))
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("TEST is not set", p.stdout + p.stderr)
        self.assertIn("verify: FAIL", p.stdout)

    def test_template_cli_help_lists_the_contract(self):
        r = Repo(self)
        r.init("--project", "app")
        out = r.cli("app", "help").stdout
        for c in ("help", "status", "test", "lint", "verify", "agent-task", "cleanup-hard"): self.assertIn(c, out)
        self.assertNotIn("shell", out)

    def test_template_cli_refuses_a_bad_task_name(self):
        r = Repo(self)
        r.init("--project", "app")
        p = r.cli("app", "agent-task", "Bad.Name")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("Next:", p.stderr)

    def test_template_cli_passes_shellcheck(self):
        if not shutil.which("shellcheck"): self.skipTest("shellcheck not installed")
        p = subprocess.run(["shellcheck", os.path.join(COMPANY_DIR, "templates", "project", ".d", "bin", "cli")],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout)


class FakeAPI:
    """GitHub's labels and issues endpoints, in memory."""
    def __init__(self, labels=(), issues=(), status=200):
        self.labels, self.issues, self.status, self.posts = set(labels), list(issues), status, []

    def __call__(self, path, method="GET", body=None, token=None):
        assert token == "tok"
        if self.status != 200: return self.status, None
        if method == "POST":
            self.posts.append((path, body))
            if path.endswith("/labels"): self.labels.add(body["name"]); return 201, {}
            self.issues.append(set(body["labels"])); return 201, {"number": len(self.issues)}
        if "/labels" in path: return 200, [{"name": n} for n in sorted(self.labels)]
        lab = path.split("labels=")[1].split("&")[0]
        return 200, [{"number": i + 1} for i, ls in enumerate(self.issues) if lab in ls][:1]


class GitHub(unittest.TestCase):
    def run_setup(self, fake, check_only=False):
        with mock.patch.object(init, "api", fake), redirect_stdout(io.StringIO()) as out:
            ok = init.github_setup("acme/widgets", "tok", check_only)
        return ok, out.getvalue()

    def test_creates_everything_on_an_empty_repo(self):
        fake = FakeAPI()
        ok, _ = self.run_setup(fake)
        self.assertTrue(ok)
        self.assertEqual(fake.labels, set(LABELS))
        self.assertEqual(sorted(sorted(i) for i in fake.issues), [["cto-log", "for-human"], ["for-human", "lessons"]])

    def test_creates_only_what_is_missing(self):
        fake = FakeAPI(labels=LABELS[:-1], issues=[{"cto-log", "for-human"}])
        ok, out = self.run_setup(fake)
        self.assertTrue(ok)
        self.assertEqual([b.get("name") or b["title"] for _, b in fake.posts], ["lessons", "Lessons inbox"])
        self.assertEqual(len(fake.issues), 2)

    def test_nothing_missing_posts_nothing(self):
        fake = FakeAPI(labels=LABELS, issues=[{"cto-log"}, {"lessons"}])
        self.assertTrue(self.run_setup(fake)[0])
        self.assertEqual(fake.posts, [])

    def test_check_only_reports_and_creates_nothing(self):
        fake = FakeAPI(labels=LABELS[:3], issues=[{"lessons"}])
        ok, out = self.run_setup(fake, check_only=True)
        self.assertFalse(ok)
        self.assertEqual(fake.posts, [])
        self.assertIn("label for-human", out); self.assertIn("issue labelled cto-log", out)

    def test_check_retries_once_when_the_issue_list_lags(self):
        """Right after init.py the issues exist but GitHub's list can lag a few seconds: one retry after a wait."""
        fake = FakeAPI(labels=LABELS, issues=[{"cto-log"}, {"lessons"}])
        orig, lagged, waits = fake.__call__, [], []
        def lagging(path, method="GET", body=None, token=None):
            if "labels=cto-log" in path and not lagged: lagged.append(path); return 200, []
            return orig(path, method, body, token)
        with mock.patch.object(init.time, "sleep", waits.append):
            ok, out = self.run_setup(lagging, check_only=True)
        self.assertTrue(ok, out)
        self.assertEqual(waits, [init.LIST_LAG]); self.assertNotIn("MISSING", out)

    def test_check_still_reports_an_issue_that_is_really_missing(self):
        fake = FakeAPI(labels=LABELS, issues=[{"lessons"}])
        with mock.patch.object(init.time, "sleep", lambda s: None):
            ok, out = self.run_setup(fake, check_only=True)
        self.assertFalse(ok); self.assertIn("MISSING  open issue labelled cto-log", out)

    def test_unreadable_repo_fails(self):
        fake = FakeAPI(status=401)
        self.assertFalse(self.run_setup(fake)[0])
        self.assertFalse(self.run_setup(fake, check_only=True)[0])
        self.assertEqual(fake.posts, [])

    def test_setup_and_check_use_the_token_and_origin_repo(self):
        r = Repo(self, origin=False)
        r.git("remote", "add", "origin", "https://github.com/acme/widgets.git")
        fake, seen = FakeAPI(), []
        orig = fake.__call__
        def api(path, method="GET", body=None, token=None): seen.append(path); return orig(path, method, body, token)
        cwd = os.getcwd(); self.addCleanup(os.chdir, cwd)
        with mock.patch.object(init, "api", api), mock.patch.object(init, "ROOT", r.repo), \
                mock.patch.dict(os.environ, {"GH_TOKEN": "tok"}), redirect_stdout(io.StringIO()):
            self.assertEqual(init.main([]), 0)
            self.assertEqual(init.main(["--check"]), 0)
        self.assertTrue(all(p.startswith("/repos/acme/widgets/") for p in seen), seen)
        self.assertEqual(fake.labels, set(LABELS))

    def test_check_fails_when_github_setup_is_missing(self):
        r = Repo(self, origin=False)
        r.git("remote", "add", "origin", "git@github.com:acme/widgets.git")
        r.init("--no-github")
        cwd = os.getcwd(); self.addCleanup(os.chdir, cwd)
        with mock.patch.object(init, "api", FakeAPI()), mock.patch.object(init, "ROOT", r.repo), \
                mock.patch.dict(os.environ, {"GH_TOKEN": "tok"}), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(init.main(["--check"]), 1)
        self.assertIn("MISSING", out.getvalue())


class Check(unittest.TestCase):
    def ready(self, docker=False):
        r = Repo(self)
        r.init("--no-github")
        if docker: r.init("--project", "app")
        else: nodocker_project(r)
        set_test(r)
        return r

    def check(self, r, **e):
        e.setdefault("MAILBOX_REPO", "acme/widgets")
        return r.init("--check", **e)

    def assertBroken(self, p, needle):
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("check: FAIL", p.stdout)
        self.assertIn(needle, p.stdout)

    def test_ready_repo_passes_and_skips_github_without_token(self):
        p = self.check(self.ready())
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("check: PASS", p.stdout)
        self.assertIn("skipped", p.stdout)

    def test_missing_root_file(self):
        r = self.ready(); os.remove(r.path("NOTEBOOK.md"))
        self.assertBroken(self.check(r), "NOTEBOOK.md")

    def test_no_github_repo(self):
        p = self.check(self.ready(), MAILBOX_REPO="")
        self.assertBroken(p, "GitHub repo")

    def test_company_not_at_the_repo_root(self):
        r = self.ready()
        os.makedirs(r.path("sub")); shutil.move(r.path(".company"), r.path("sub", ".company"))
        p = subprocess.run([sys.executable, r.path("sub", ".company", "tools", "init.py"), "--check"], cwd=r.repo,
                           env=env(MAILBOX_REPO="acme/widgets"), capture_output=True, text=True)
        self.assertBroken(p, "repo root")

    def test_cli_not_executable(self):
        r = self.ready(); os.chmod(r.path("app", ".d", "bin", "cli"), 0o644)
        self.assertBroken(self.check(r), "app/.d/bin/cli is executable")

    def test_cli_missing_a_contract_command(self):
        r = self.ready()
        cli = r.path("app", ".d", "bin", "cli")
        text = open(cli).read().replace("cleanup-hard", "cleanup-soft")
        with open(cli, "w") as f: f.write(text)
        self.assertBroken(self.check(r), "missing: cleanup-hard")

    def test_missing_agents_md(self):
        r = self.ready(); os.remove(r.path("app", "AGENTS.md"))
        self.assertBroken(self.check(r), "app/AGENTS.md")

    def test_docker_project_passes_when_docker_info_works(self):
        p = self.check(self.ready(docker=True), PATH=fake_docker(self, 0))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("ok       docker info", p.stdout)

    def test_docker_project_fails_when_docker_info_fails(self):
        self.assertBroken(self.check(self.ready(docker=True), PATH=fake_docker(self, 1)), "docker info")

    def test_docker_project_fails_without_docker(self):
        self.assertBroken(self.check(self.ready(docker=True), PATH=path_without_docker(self)), "docker info")

    def test_claude_and_docker_are_only_warnings(self):
        r = self.ready()
        bare = os.path.join(r.root, "bin")
        os.makedirs(bare)
        for tool in ("git", "bash"): os.symlink(shutil.which(tool), os.path.join(bare, tool))
        p = self.check(r, PATH=bare)
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertIn("warn", p.stdout)


def path_without_docker(test):
    """A PATH with every tool of the current one except docker."""
    d = tempfile.mkdtemp(prefix="nodocker-"); test.addCleanup(shutil.rmtree, d, True)
    for p in os.environ.get("PATH", "").split(os.pathsep):
        if not os.path.isdir(p): continue
        for n in os.listdir(p):
            if n.startswith("docker") or os.path.exists(os.path.join(d, n)): continue
            src = os.path.join(p, n)
            if os.path.isfile(src) and os.access(src, os.X_OK): os.symlink(src, os.path.join(d, n))
    assert shutil.which("docker", path=d) is None
    return d


class EndToEnd(unittest.TestCase):
    """Copy only .company/ into a fresh repo, install, add a project, and run it through the real gate with no
    docker on PATH."""
    def install(self):
        r = Repo(self)
        for args in (["--no-github"], ["--project", "app"]):
            p = r.init(*args); self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        return r

    def feature(self, r):
        """Branch `feature` with a passing commit and a failing one; returns their SHAs (back on main)."""
        r.git("checkout", "-qb", "feature")
        r.write("app/tests/test_more.py", PASSING.replace("class T", "class More"))
        good = r.commit("more tests")
        r.write("app/tests/test_broken.py", FAILING)
        bad = r.commit("a failing test")
        r.git("checkout", "-q", "main")
        return good, bad

    def assertClean(self, r):
        self.assertEqual(len(r.git("worktree", "list").splitlines()), 1, r.git("worktree", "list"))
        self.assertEqual(r.git("branch", "--list", "gate-*"), "")
        self.assertEqual(r.git("status", "--porcelain"), "")

    def test_fresh_repo_template_project_without_docker_could_not_run(self):
        r = self.install()
        set_test(r)
        r.commit("install the company")
        r.git("push", "-q", "origin", "main"); r.git("fetch", "-q", "origin")
        good, _ = self.feature(r)
        gate = load(r.path(".company", "gate.py"), "company_gate_e2e_docker")
        with mock.patch.dict(os.environ, dict(GIT_ENV, PATH=path_without_docker(self))):
            res = gate.run_gate(r.repo, 1, good, limit=300)
        self.assertEqual(res.verdict, gate.COULD_NOT_RUN, res.text())
        self.assertIn("docker info failed", res.why)
        self.assertIn("No such file", res.why)
        self.assertClean(r)

    def test_no_docker_project_through_the_gate_pass_and_fail(self):
        r = Repo(self)
        p = r.init("--no-github"); self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        nodocker_project(r)
        set_test(r)
        r.commit("install the company")
        r.git("push", "-q", "origin", "main"); r.git("fetch", "-q", "origin")

        p = r.init("--check", MAILBOX_REPO="acme/widgets", PATH=path_without_docker(self))
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertIn("skipped", p.stdout)

        p = r.cli("app", "verify")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("verify: PASS", p.stdout)

        # agent-task + cleanup-hard (inside the task) leave no worktree; a second one cleaned from the main checkout
        p = r.cli("app", "agent-task", "t1"); self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertTrue(os.path.islink(r.path("app", ".a", "t1")))
        self.assertTrue(os.path.isfile(r.path("app", ".a", "t1", ".d", "bin", "cli")))
        p = r.cli("app", "verify", cwd=r.path("app", ".a", "t1")); self.assertEqual(p.returncode, 0, p.stdout)
        p = r.cli("app", "cleanup-hard", cwd=r.path("app", ".a", "t1")); self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        r.cli("app", "agent-task", "t2")
        p = r.cli("app", "cleanup-hard"); self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(os.listdir(r.path("app", ".a", ".wt")) if os.path.isdir(r.path("app", ".a", ".wt")) else [], [])
        self.assertFalse(os.path.lexists(r.path("app", ".a", "t1")))
        self.assertClean(r)

        # a feature branch through the real gate (the copy's gate.py, like the Team Lead loads main's), no docker
        gate = load(r.path(".company", "gate.py"), "company_gate_e2e")
        good, bad = self.feature(r)
        with mock.patch.dict(os.environ, dict(GIT_ENV, PATH=path_without_docker(self))):
            res = gate.run_gate(r.repo, 1, good, limit=300)
            self.assertEqual(res.verdict, gate.PASS, res.text())
            self.assertIn(".d/bin/cli verify -> exit 0", res.text())
            res = gate.run_gate(r.repo, 2, bad, limit=300)
        self.assertEqual(res.verdict, gate.FAIL, res.text())
        self.assertIn("verify", res.failed.cmd)
        self.assertIn("test_broken", res.text())
        self.assertNotIn("docker", res.text())
        self.assertClean(r)


if __name__ == "__main__":
    unittest.main()
