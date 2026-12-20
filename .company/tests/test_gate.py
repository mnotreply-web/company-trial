"""The merge gate (.company/gate.py): plain code, no model, after a review PASS and before for-human.
Fake subprocess (gate.run_cmd), git, docker and GitHub API; no network.
Run: python3 -m unittest discover -s .company/tests"""
import os, shutil, subprocess, sys, tempfile, time, types, unittest

os.environ.setdefault("GH_TOKEN", "test-token")
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import team_lead, gate
from test_loop import FakeGitHub, fake_gate, drain_security
REAL_RUN_CMD = gate.run_cmd

SHA = "abcdef1234567890abcdef1234567890abcdef12"
NEW = "1234567890abcdef1234567890abcdef12345678"
TASK = "gate-2-abcdef12"
COMPANY_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
MAIN_TESTS = 150
TREE = ["proj/.d/bin/cli", "proj/.d/compose.yaml", "proj/src/a.py", "plain/.d/bin/cli", "plain/t.py",
        "dock/.d/bin/cli", "dock/.d/Dockerfile", ".company/templates/project/.d/bin/cli", "docs/architecture.md", ".company/team_lead.py", ".company/tools/map-check.sh",
        "other/.d/bin/cli", "other/deep/.d/bin/cli", "other/deep/x.py", "other/y.py"]


class FakeSh:
    """gate.run_cmd stand-in: records every call; answers by rule (first match of argv text wins)."""
    def __init__(self, root, files=("proj/src/a.py",)):
        self.root, self.calls, self.rules = root, [], []
        self.files, self.tree, self.main_tree = list(files), list(TREE), list(TREE)
        self.ran_tests = MAIN_TESTS      # what the PR's unittest run prints ("Ran N tests"): never trusted
        self.pr_tests = MAIN_TESTS       # what main's loader counts in the PR's tree

    def on(self, needle, rc=0, out="", exc=None):
        self.rules.insert(0, (needle, rc, out, exc)); return self

    def __call__(self, argv, cwd, env, timeout, tick=None, kill=None):
        self.calls.append(types.SimpleNamespace(argv=list(argv), cwd=cwd, env=env, timeout=timeout))
        if timeout <= 0: raise gate.Expired("")               # like the real run_cmd
        text = " ".join(argv)
        for needle, rc, out, exc in self.rules:
            if needle in text:
                if exc: raise exc
                return rc, out
        if argv[:2] == ["git", "diff"]: return 0, "".join(f + "\0" for f in self.files)
        if argv[:2] == ["git", "ls-tree"]:
            return 0, "".join(f + "\0" for f in (self.tree if argv[-1] == SHA else self.main_tree))
        if argv[:3] == ["python3", "-I", "-c"]:                # main's loader: writes the count to the file in argv[-1]
            with open(argv[-1], "w") as f: f.write("%d" % (MAIN_TESTS if cwd == self.root else self.pr_tests))
            return 0, "Ran 999 tests in 0.1s\n"               # anything a test module prints is ignored
        if argv[:4] == ["git", "worktree", "add", "--detach"]:   # like git: the SHA's clis appear in the new worktree
            for f in self.tree:
                if f.endswith(".d/bin/cli"):
                    os.makedirs(os.path.dirname(os.path.join(argv[4], f)), exist_ok=True)
                    open(os.path.join(argv[4], f), "w").close()
            return 0, ""
        if "unittest" in argv: return 0, "....\n----\nRan %d tests in 1.0s\n\nOK\n" % self.ran_tests
        if argv[:2] == [".d/bin/cli", "agent-task"]:
            wt = os.path.join(cwd, ".a", argv[2]); os.makedirs(wt, exist_ok=True)
        if argv[:2] == [".d/bin/cli", "cleanup-hard"]: shutil.rmtree(cwd, ignore_errors=True)
        return 0, "ok\n"

    def texts(self): return [" ".join(c.argv) for c in self.calls]
    def find(self, needle): return [c for c in self.calls if needle in " ".join(c.argv)]


class GateBase(unittest.TestCase):
    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.root, True)
        for p in ("proj", "other", "other/deep", "plain", "dock"):
            os.makedirs(os.path.join(self.root, p, ".d", "bin"))
            open(os.path.join(self.root, p, ".d", "bin", "cli"), "w").close()
        self.sh = FakeSh(self.root)
        self.patch(gate, "run_cmd", self.sh)

    def patch(self, mod, name, val):
        old = getattr(mod, name); setattr(mod, name, val)
        self.addCleanup(setattr, mod, name, old)

    def run_gate(self, **kw): return gate.run_gate(self.root, 2, SHA, **kw)


class GatePass(GateBase):
    def test_pass_runs_verify_in_the_task_worktree_and_map_check_from_main(self):
        r = self.run_gate()
        self.assertEqual(r.verdict, gate.PASS, r.text())
        at = self.sh.find("agent-task")[0]
        self.assertEqual((at.argv, at.cwd), ([".d/bin/cli", "agent-task", TASK], os.path.join(self.root, "proj")))
        v = self.sh.find("cli verify")[0]
        self.assertEqual(v.cwd, os.path.join(self.root, "proj", ".a", TASK))
        mc = self.sh.find("map-check")[0]
        self.assertEqual(mc.argv, [os.path.join(gate.HERE, "tools", "map-check.sh"), "origin/main"])
        self.assertEqual(gate.HERE, COMPANY_DIR)                  # main's copy: the Team Lead loads gate.py from main
        wt = self.sh.find("worktree add")[0].argv
        self.assertEqual(wt[:4] + wt[5:], ["git", "worktree", "add", "--detach", SHA])
        self.assertEqual(mc.cwd, wt[4])                       # pointed at the PR's SHA, run from main's file
        self.assertIn("git diff --no-renames -z --name-only origin/main...%s" % SHA, self.sh.texts())
        t = r.text()
        self.assertTrue(t.startswith("team-lead: gate PASS " + SHA), t)
        self.assertIn(".d/bin/cli verify -> exit 0", t)
        self.assertIn("map-check.sh origin/main -> exit 0", t)

    def test_branch_made_at_the_sha_and_everything_cleaned(self):
        self.run_gate()
        texts = self.sh.texts()
        self.assertIn("git branch -f %s %s" % (TASK, SHA), texts)
        self.assertLess(texts.index("git branch -f %s %s" % (TASK, SHA)), texts.index(".d/bin/cli agent-task " + TASK))
        self.assertIn(".d/bin/cli cleanup-hard", texts)
        self.assertEqual(texts.count("git branch -D " + TASK), 1)
        self.assertTrue(any(t.startswith("git worktree remove --force ") for t in texts))
        self.assertNotIn("docker compose", " ".join(texts))   # cleanup-hard worked: no fallback


class NearestCli(GateBase):
    def test_nearest_folder_with_a_cli_in_the_sha(self):
        files = ["proj/src/a.py", "other/deep/x.py", "other/y.py", "docs/architecture.md", "gone/.d/bin/cli", "gone/a.py",
                 "README.md"]
        self.assertEqual(gate.touched_projects(files, TREE), ["other", "other/deep", "proj"])

    def test_only_touched_projects_are_verified(self):
        self.sh.files = ["other/deep/x.py", "docs/architecture.md"]
        self.run_gate()
        self.assertEqual([c.cwd for c in self.sh.find("agent-task")], [os.path.join(self.root, "other", "deep")])

    def test_no_project_touched_no_docker_no_verify(self):
        self.sh.files = ["docs/architecture.md"]
        r = self.run_gate()
        self.assertEqual(r.verdict, gate.PASS)
        self.assertEqual(self.sh.find("docker") + self.sh.find("verify") + self.sh.find("agent-task"), [])

    def test_deleted_project_is_skipped(self):
        self.sh.files = ["gone/.d/bin/cli", "gone/a.py"]
        self.assertEqual(self.run_gate().verdict, gate.PASS)
        self.assertEqual(self.sh.find("agent-task"), [])


class DockerOnlyWhereUsed(GateBase):
    """docker runs only for a touched project that uses it: a Compose file (any of its 4 names) or Dockerfile under .d/ at the SHA."""
    def test_uses_docker(self):
        self.assertTrue(gate.uses_docker("proj", TREE))            # compose.yaml (a Docker project)
        self.assertTrue(gate.uses_docker("dock", TREE))            # Dockerfile only
        self.assertFalse(gate.uses_docker("plain", TREE))
        self.assertTrue(gate.uses_docker("", [".d/compose.yaml", ".d/bin/cli"]))
        self.assertFalse(gate.uses_docker("", ["plain/.d/compose.yaml", ".d/bin/cli"]))

    def test_every_compose_file_name(self):
        """Compose's own default names (compose-go DefaultFileNames) plus Dockerfile, in one list."""
        self.assertEqual(gate.DOCKER_FILES, ("compose.yaml", "compose.yml", "docker-compose.yml", "docker-compose.yaml",
                                             "Dockerfile"))
        for f in ("compose.yaml", "compose.yml", "docker-compose.yml", "docker-compose.yaml", "Dockerfile"):
            with self.subTest(f=f):
                self.assertTrue(gate.uses_docker("p", ["p/.d/bin/cli", "p/.d/" + f]))
                self.assertTrue(gate.uses_docker("", [".d/bin/cli", ".d/" + f]))
                self.assertFalse(gate.uses_docker("p", ["p/.d/bin/cli", "p/" + f]))     # only under .d/
        self.assertFalse(gate.uses_docker("p", ["p/.d/bin/cli", "p/.d/compose.override.yaml", "p/.d/compose.json"]))

    def test_every_compose_name_gets_docker_info_and_compose_fallback(self):
        """Pre-check and cleanup both follow the list: Docker down is 'could not run', a failed cleanup-hard
        falls back to compose down, for every name."""
        for f in ("compose.yml", "docker-compose.yml", "docker-compose.yaml"):
            with self.subTest(f=f, step="docker info"):
                self.sh.calls.clear(); self.sh.rules.clear()
                self.sh.tree = ["plain/.d/bin/cli", "plain/t.py", "plain/.d/" + f, "docs/architecture.md"]
                self.sh.files = ["plain/t.py"]
                self.sh.on("docker info", rc=1, out="Cannot connect to the Docker daemon")
                self.assertEqual(self.run_gate().verdict, gate.COULD_NOT_RUN)
                self.assertEqual(self.sh.find("verify"), [])
            with self.subTest(f=f, step="cleanup"):
                self.sh.calls.clear(); self.sh.rules.clear()
                self.sh.tree = ["plain/.d/bin/cli", "plain/t.py", "plain/.d/" + f, "docs/architecture.md"]
                self.sh.files = ["plain/t.py"]
                self.sh.on("cleanup-hard", rc=1, out="boom")
                self.run_gate()
                self.assertEqual([c.argv[3] for c in self.sh.find("docker compose")], ["plain-" + TASK])

    def test_non_docker_project_makes_no_docker_call(self):
        self.sh.files = ["plain/t.py"]
        self.sh.on("docker", rc=127, out="docker: not found")
        r = self.run_gate()
        self.assertEqual(r.verdict, gate.PASS, r.text())
        self.assertEqual(self.sh.find("docker"), [])
        self.assertEqual(self.sh.find("cli verify")[0].cwd, os.path.join(self.root, "plain", ".a", TASK))

    def test_non_docker_fallback_cleanup_makes_no_docker_call(self):
        self.sh.files = ["plain/t.py"]
        self.sh.on("cleanup-hard", rc=1)
        r = self.run_gate()
        self.assertEqual(r.verdict, gate.PASS, r.text())
        self.assertEqual(self.sh.find("docker"), [])
        self.assertIn("git worktree remove --force %s" % os.path.join(self.root, "plain", ".a", ".wt", TASK), self.sh.texts())

    def test_docker_project_still_runs_docker_info(self):
        for files in (["proj/src/a.py"], ["dock/x"], ["plain/t.py", "proj/src/a.py"]):
            with self.subTest(files):
                self.sh.calls.clear(); self.sh.files = files
                self.assertEqual(self.run_gate().verdict, gate.PASS)
                self.assertEqual(self.sh.texts().count("docker info"), 1)
                self.assertLess(self.sh.texts().index("docker info"), self.sh.texts().index(".d/bin/cli agent-task " + TASK))

    def test_mixed_fallback_only_for_the_docker_project(self):
        self.sh.files = ["plain/t.py", "proj/src/a.py"]
        self.sh.on("cleanup-hard", rc=1)
        self.run_gate()
        downs = self.sh.find("docker compose")
        self.assertEqual([c.argv[3] for c in downs], ["proj-" + TASK])

    def test_project_template_in_the_company_is_not_a_project(self):
        self.sh.files = [".company/templates/project/.d/bin/cli"]
        self.sh.tree = [f for f in TREE if not f.startswith(".company/templates")]   # main has no template yet
        self.assertEqual(gate.touched_projects([".company/templates/project/.d/bin/cli"], TREE), [])
        self.assertEqual(self.run_gate().verdict, gate.PASS)
        self.assertEqual(self.sh.find("agent-task"), [])


class LostCli(GateBase):
    """A cli that is on main but gone at the PR's SHA (moved or deleted, project still there) is a gate FAIL: else
    that project's verify would be skipped."""
    def test_moved_cli_fails(self):
        self.sh.tree = [p for p in TREE if p != "proj/.d/bin/cli"] + ["proj/.d/bin/cli2"]
        self.sh.files = ["proj/.d/bin/cli", "proj/.d/bin/cli2", "proj/src/a.py"]
        r = self.run_gate()
        self.assertEqual(r.verdict, gate.FAIL, r.text())
        self.assertIn("proj/.d/bin/cli", r.text())
        self.assertEqual(self.sh.find("agent-task"), [])
        self.assertIn("proj/.d/bin/cli", r.gate_files)

    def test_root_project_cli_removed_fails(self):
        self.sh.main_tree = TREE + [".d/bin/cli"]
        self.assertEqual(self.run_gate().verdict, gate.FAIL)

    def test_project_deleted_as_a_whole_passes(self):
        self.sh.main_tree = TREE + ["gone/.d/bin/cli", "gone/a.py"]
        self.sh.files = ["gone/.d/bin/cli", "gone/a.py"]
        self.assertEqual(self.run_gate().verdict, gate.PASS)


class TemplatesAreNotProjects(GateBase):
    """Everything under .company/ is the company's own tree (the company step covers it): a project template there
    (with its own .d/bin/cli) is never a project to verify."""
    TEMPLATE = [".company/templates/project/.d/bin/cli", ".company/templates/project/AGENTS.md",
                ".company/templates/project/.company-map"]

    def test_pr_touching_only_the_template_runs_no_project_step(self):
        self.sh.tree = TREE + self.TEMPLATE
        self.sh.files = list(self.TEMPLATE)
        r = self.run_gate()
        self.assertEqual(r.verdict, gate.PASS, r.text())
        self.assertEqual(self.sh.find("agent-task") + self.sh.find("cli verify") + self.sh.find("docker"), [])
        self.assertTrue(self.sh.find("unittest"))                # the company step still runs

    def test_template_is_never_a_project_home(self):
        self.assertEqual(gate.touched_projects([".company/templates/project/x.py"], TREE + self.TEMPLATE), [])
        self.assertEqual(gate.lost_clis(TREE + self.TEMPLATE, TREE + [".company/templates/project/AGENTS.md"]), [])


class NewProject(GateBase):
    """A project at the PR's SHA whose .d/bin/cli is not on main: main's CLI can't open it, so its agent-task runs
    with the cli from a detached worktree at the SHA (same secret stripping), then verify as usual."""
    ADDED = ["newp/.d/bin/cli", "newp/AGENTS.md", "newp/.company-map", "newp/src/a.py"]

    def setUp(self):
        super().setUp()
        self.sh.tree = TREE + self.ADDED
        self.sh.files = list(self.ADDED)

    def test_new_project_runs_agent_task_from_the_shas_cli_then_verify(self):
        r = self.run_gate()
        self.assertEqual(r.verdict, gate.PASS, r.text())
        wt = self.sh.find("worktree add")[0].argv
        self.assertEqual(wt[:4] + wt[5:], ["git", "worktree", "add", "--detach", SHA])
        home = os.path.join(wt[4], "newp")
        at = self.sh.find("agent-task")
        self.assertEqual([(c.argv, c.cwd) for c in at], [([".d/bin/cli", "agent-task", TASK], home)])
        self.assertNotIn("GH_TOKEN", at[0].env)
        v = self.sh.find("cli verify")
        self.assertEqual([c.cwd for c in v], [os.path.join(home, ".a", TASK)])
        texts = self.sh.texts()
        self.assertLess(texts.index("git branch -f %s %s" % (TASK, SHA)), texts.index(".d/bin/cli agent-task " + TASK))
        self.assertIn(".d/bin/cli cleanup-hard", texts)
        self.assertEqual(texts.count("git branch -D " + TASK), 1)
        self.assertIn("git worktree remove --force " + wt[4], texts)
        self.assertLess(texts.index(".d/bin/cli cleanup-hard"), texts.index("git worktree remove --force " + wt[4]))
        self.assertFalse(os.path.exists(wt[4]))

    def test_new_project_verify_fail_is_a_gate_fail_and_cleans(self):
        self.sh.on("cli verify", rc=1, out="FAILED newp")
        r = self.run_gate()
        self.assertEqual(r.verdict, gate.FAIL, r.text())
        self.assertIn("FAILED newp", r.text())
        wt = self.sh.find("worktree add")[0].argv[4]
        texts = self.sh.texts()
        self.assertIn(".d/bin/cli cleanup-hard", texts)
        self.assertIn("git branch -D " + TASK, texts)
        self.assertIn("git worktree remove --force " + wt, texts)

    def test_new_project_failed_cleanup_hard_falls_back_inside_the_sha_worktree(self):
        self.sh.tree = TREE + self.ADDED + ["newp/.d/compose.yaml"]     # a Docker project: compose fallback too
        self.sh.on("cleanup-hard", rc=1)
        r = self.run_gate()
        self.assertEqual(r.verdict, gate.PASS, r.text())
        wt = self.sh.find("worktree add")[0].argv[4]
        texts = self.sh.texts()
        self.assertIn("docker compose -p newp-%s down --rmi all --volumes" % TASK, texts)
        self.assertIn("git worktree remove --force %s" % os.path.join(wt, "newp", ".a", ".wt", TASK), texts)
        self.assertIn("git worktree remove --force " + wt, texts)
        self.assertIn("git branch -D " + TASK, texts)

    def test_new_no_docker_project_failed_cleanup_hard_skips_docker(self):
        self.sh.on("cleanup-hard", rc=1)
        r = self.run_gate()
        self.assertEqual(r.verdict, gate.PASS, r.text())
        wt = self.sh.find("worktree add")[0].argv[4]
        texts = self.sh.texts()
        self.assertEqual(self.sh.find("docker"), [])
        self.assertIn("git worktree remove --force %s" % os.path.join(wt, "newp", ".a", ".wt", TASK), texts)
        self.assertIn("git branch -D " + TASK, texts)

    def test_existing_project_still_uses_mains_cli(self):
        self.sh.files = self.ADDED + ["proj/src/a.py"]
        self.run_gate()
        cwds = [c.cwd for c in self.sh.find("agent-task")]
        self.assertEqual(len(cwds), 2)
        self.assertIn(os.path.join(self.root, "proj"), cwds)
        self.assertEqual(len(self.sh.find("worktree add --detach")), 2)   # newp's, then the repo checks'

    def test_missing_cli_on_main_still_fails(self):
        self.sh.tree = [p for p in TREE if p != "proj/.d/bin/cli"] + self.ADDED
        self.sh.files = ["proj/.d/bin/cli"] + self.ADDED
        r = self.run_gate()
        self.assertEqual(r.verdict, gate.FAIL, r.text())
        self.assertIn("proj/.d/bin/cli", r.text())
        self.assertEqual(self.sh.find("agent-task"), [])


class MovedGateFiles(GateBase):
    """Real git: a PR that only moves (git mv) a gate file still lists it, under its old path."""
    MOVES = {".company/gate.py": ".company/gate2.py", ".company/gate.json": ".company/gate2.json",
             ".company/team_lead.py": ".company/lead.py", ".company/tools/map-check.sh": ".company/map-check.sh",
             "proj/.d/bin/cli": "proj/.d/cli", "proj/.company-map": "proj/company-map",
             ".github/workflows/ci.yml": "workflows/ci.yml"}

    def setUp(self):
        super().setUp()
        self.repo = os.path.join(self.root, "repo")
        git = lambda *a: subprocess.run(["git"] + list(a), cwd=self.repo, capture_output=True, text=True, check=True)
        os.makedirs(self.repo); git("init", "-q", "-b", "main")
        git("config", "user.email", "t@t"); git("config", "user.name", "t")
        for f in self.MOVES:
            path = os.path.join(self.repo, f); os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as fh: fh.write("content of %s\n" % f * 20)
        git("add", "-A"); git("commit", "-qm", "base"); git("branch", "base")
        self.git = git
        real = REAL_RUN_CMD
        def sh(argv, cwd, env, timeout, tick=None, kill=None):   # the gate's git diff/ls-tree on the real repo
            if argv[:2] in (["git", "diff"], ["git", "ls-tree"]): return real(argv, self.repo, env, timeout)
            return self.sh(argv, cwd, env, timeout, tick, kill)
        self.patch(gate, "run_cmd", sh)

    def test_each_kind_of_gate_file_moved(self):
        for old, new in self.MOVES.items():
            with self.subTest(old):
                self.git("checkout", "-q", "-B", "work", "base")
                os.makedirs(os.path.dirname(os.path.join(self.repo, new)), exist_ok=True)
                self.git("mv", old, new); self.git("commit", "-qm", "move")
                sha = self.git("rev-parse", "HEAD").stdout.strip()
                r = gate.run_gate(self.root, 2, sha, base="base")
                self.assertIn(old, r.gate_files, r.text())
                if old.endswith(".d/bin/cli"): self.assertEqual(r.verdict, gate.FAIL, r.text())   # and its verify not skipped
                else: self.assertIn(gate.APPROVAL, r.text())


class EachCheckFails(GateBase):
    def assertFail(self, needle, r):
        self.assertEqual(r.verdict, gate.FAIL, r.text())
        t = r.text()
        self.assertTrue(t.startswith("FAIL\nteam-lead: gate " + SHA), t)
        self.assertIn(needle, r.failed.cmd)
        return t

    def test_each_check_failing_is_a_gate_fail_with_its_last_40_lines(self):
        self.sh.files = ["proj/a.py", ".company/team_lead.py"]
        for needle in ("agent-task", "cli verify", "unittest", "map-check"):
            with self.subTest(needle):
                self.sh.calls.clear(); self.sh.rules.clear()
                self.sh.on(needle, rc=3, out="\n".join("line %d" % i for i in range(100)))
                t = self.assertFail(needle, self.run_gate())
                self.assertIn("exit 3", t)
                self.assertIn("line 99", t); self.assertIn("line 60", t); self.assertNotIn("line 59\n", t)
                self.assertIn("git branch -D " + TASK, self.sh.texts())    # cleanup always runs

    def test_company_touched_runs_unit_tests_from_the_pr_worktree(self):
        self.sh.files = [".company/README.md"]
        self.assertEqual(self.run_gate().verdict, gate.PASS)
        ut = self.sh.find("unittest")[0]
        self.assertEqual(ut.argv, ["python3", "-m", "unittest", "discover", "-s", ".company/tests"])
        self.assertEqual(ut.cwd, self.sh.find("worktree add")[0].argv[4])
        counts = self.sh.find("python3 -I -c")
        self.assertEqual([c.cwd for c in counts], [ut.cwd, self.root])  # the PR's tree and main, same code
        self.assertTrue(all(c.argv[3] == gate.COUNT and c.argv[4] == ".company/tests" for c in counts))

    def test_company_not_touched_no_unit_tests(self):
        self.run_gate()
        self.assertEqual(self.sh.find("unittest"), [])

    def test_fewer_tests_than_main_fails(self):
        self.sh.files = [".company/tests/test_loop.py"]
        self.sh.ran_tests = MAIN_TESTS - 1
        self.sh.pr_tests = MAIN_TESTS - 1
        t = self.assertFail("unit test count", self.run_gate())
        self.assertIn("the PR has %d tests, main has %d" % (MAIN_TESTS - 1, MAIN_TESTS), t)

    def test_printed_ran_999_does_not_change_the_count(self):
        self.sh.files = [".company/tests/test_loop.py"]
        self.sh.ran_tests = 999                                # a PR test prints a fake "Ran 999 tests"
        self.sh.pr_tests = MAIN_TESTS - 5
        t = self.assertFail("unit test count", self.run_gate())
        self.assertIn("the PR has %d tests, main has %d" % (MAIN_TESTS - 5, MAIN_TESTS), t)
        self.assertNotIn("999 tests, main", t)

    def test_more_tests_than_main_passes_with_the_count_in_the_steps(self):
        self.sh.files = [".company/gate.py"]
        self.sh.pr_tests = MAIN_TESTS + 3
        r = self.run_gate()
        self.assertEqual(r.verdict, gate.PASS, r.text())
        self.assertIn("tests counted %d, main has %d -> exit 0" % (MAIN_TESTS + 3, MAIN_TESTS), r.text())

    def test_pr_count_that_writes_no_number_fails(self):
        self.sh.files = [".company/gate.py"]
        self.sh.on("python3 -I -c", rc=1, out="ImportError: boom")
        self.assertEqual(self.run_gate().verdict, gate.FAIL)

    def test_real_count_ignores_what_a_test_module_prints(self):
        self.patch(gate, "run_cmd", REAL_RUN_CMD)
        tree = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, tree, True)
        os.makedirs(os.path.join(tree, ".company", "tests"))
        with open(os.path.join(tree, ".company", "tests", "test_x.py"), "w") as f:
            f.write("import unittest\nprint('Ran 999 tests in 0.1s')\nprint(999)\n"
                    "class T(unittest.TestCase):\n    def test_a(self): pass\n    def test_b(self): pass\n")
        g = gate.Gate(self.root, 2, SHA)
        self.assertEqual(g.count_tests(tree, ".company/tests"), 2)

    def test_timeout_is_fail_and_cleanup_still_runs(self):
        self.sh.on("cli verify", exc=gate.Expired("slow\nstill slow"))
        r = self.run_gate()
        t = self.assertFail("verify", r)
        self.assertIn("timed out", t); self.assertIn("still slow", t)
        self.assertIn(".d/bin/cli cleanup-hard", self.sh.texts())
        self.assertIn("git branch -D " + TASK, self.sh.texts())

    def test_whole_gate_limit_is_shared_and_cleanup_gets_its_own(self):
        self.run_gate(limit=100)
        checks = [c for c in self.sh.calls if c.timeout != gate.CLEANUP_LIMIT]
        self.assertTrue(checks)
        self.assertTrue(all(0 < c.timeout <= 100 for c in checks), [c.timeout for c in checks])
        self.assertTrue(self.sh.find("cleanup-hard")[0].timeout == gate.CLEANUP_LIMIT)

    def test_limit_already_used_up_is_fail_and_nothing_left_behind(self):
        r = self.run_gate(limit=0)
        self.assertEqual(r.verdict, gate.FAIL, r.text())
        self.assertIn("timed out", r.text())

    def test_invalid_gate_json_fails(self):
        d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, d, True)
        for bad in ("{not json", "[]", '{"project": [["verify"]], "company": []}', '{"project": "verify", "company": [], "always": []}',
                    '{"project": [[]], "company": [], "always": []}', '{"project": [["verify"]], "company": [], "always": [], "x": []}',
                    '{"project": [["verify", 1]], "company": [], "always": []}'):
            with self.subTest(bad):
                path = os.path.join(d, "gate.json")
                with open(path, "w") as f: f.write(bad)
                self.sh.calls.clear()
                t = self.assertFail("gate.json", self.run_gate(config=path))
                self.assertIn("invalid gate.json", t)
                self.assertEqual(self.sh.calls, [])

    def test_shipped_gate_json_is_valid(self):
        cfg = gate.load_config()
        self.assertEqual(cfg["project"], [["verify"]])
        self.assertIn("map-check", " ".join(sum(cfg["always"], [])))


class CleanupFallback(GateBase):
    def test_failed_cleanup_hard_falls_back(self):
        self.sh.on("cleanup-hard", rc=1, out="Uncommitted changes in this worktree.")
        r = self.run_gate()
        texts = self.sh.texts()
        self.assertIn("docker compose -p proj-%s down --rmi all --volumes" % TASK, texts)
        self.assertIn("git worktree remove --force %s" % os.path.join(self.root, "proj", ".a", ".wt", TASK), texts)
        self.assertIn("git worktree prune", texts)
        i = texts.index("git worktree prune")
        self.assertIn("git branch -D " + TASK, texts[i:])
        self.assertEqual(r.verdict, gate.PASS)                 # cleanup problems are notes, not verdicts
        self.assertIn("cleanup-hard failed", r.text())

    def test_cleanup_after_timeout_and_failed_cleanup_hard(self):
        self.sh.on("cli verify", exc=gate.Expired("")).on("cleanup-hard", rc=1)
        r = self.run_gate()
        self.assertEqual(r.verdict, gate.FAIL)
        self.assertIn("docker compose -p proj-%s down --rmi all --volumes" % TASK, self.sh.texts())
        self.assertIn("git branch -D " + TASK, self.sh.texts())

    def test_stop_kills_and_cleans(self):
        self.sh.on("cli verify", exc=gate.Stopped())
        r = self.run_gate()
        self.assertEqual(r.verdict, gate.STOPPED)
        self.assertIn(".d/bin/cli cleanup-hard", self.sh.texts())
        self.assertIn("git branch -D " + TASK, self.sh.texts())


class CouldNotRun(GateBase):
    def test_setup_failures_are_could_not_run(self):
        for needle in ("git diff", "git ls-tree", "docker info", "worktree add", "git branch -f"):
            with self.subTest(needle):
                self.sh.calls.clear(); self.sh.rules.clear()
                self.sh.on(needle, rc=128, out="fatal: boom")
                r = self.run_gate()
                self.assertEqual(r.verdict, gate.COULD_NOT_RUN, r.text())
                self.assertIn("boom", r.text())
                self.assertTrue(r.text().startswith("team-lead: gate could not run at " + SHA))


class Environment(GateBase):
    def test_no_tokens_keys_or_secrets_in_any_gate_subprocess(self):
        env = {"GH_TOKEN": "t", "MY_TOKEN": "t", "github_token": "t", "ANTHROPIC_API_KEY": "k", "SSH_KEYFILE": "k",
               "AWS_SECRET_ACCESS_KEY": "s", "client_secret": "s", "PATH": "/usr/bin", "HOME": "/home/x"}
        self.patch(gate.os, "environ", env)
        self.sh.files = ["proj/a.py", ".company/x.py"]
        self.run_gate()
        self.assertTrue(self.sh.calls)
        for c in self.sh.calls:
            self.assertEqual(c.env, {"PATH": "/usr/bin", "HOME": "/home/x"}, c.argv)


class GitEnvConfig(unittest.TestCase):
    def test_env_git_config_is_dropped_as_a_whole(self):
        # found in the real run: dropping only GIT_CONFIG_KEY_0 left GIT_CONFIG_COUNT=1 and every git call failed
        env = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.extraheader", "GIT_CONFIG_VALUE_0": "Authorization: x",
               "GIT_CONFIG_PARAMETERS": "'a.b'='c'", "GIT_EDITOR": "vi", "PATH": "/bin"}
        self.assertEqual(gate.clean_env(env), {"GIT_EDITOR": "vi", "PATH": "/bin"})

    def test_git_works_with_the_clean_env(self):
        env = dict(os.environ, GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.pager", GIT_CONFIG_VALUE_0="cat")
        rc, out = gate.run_cmd(["git", "rev-parse", "--is-inside-work-tree"], COMPANY_DIR, gate.clean_env(env), 30)
        self.assertEqual((rc, out.strip()), (0, "true"))


class GateFiles(unittest.TestCase):
    def test_gate_files(self):
        for f in (".company/gate.py", ".company/gate.json", ".company/team_lead.py", ".company/tools/map-check.sh", ".company/tools/x/y",
                  "hello/.d/bin/cli", "hello/.d/bin/_cli/init", "a/b/.d/bin/x", ".d/bin/cli", "hello/.company-map",
                  ".company-map", ".github/workflows/ci.yml", ".github/CODEOWNERS"):
            self.assertTrue(gate.is_gate_file(f), f)
        for f in (".company/README.md", ".company/team_lead.py.bak", ".company/tests/test_gate.py", "hello/.d/compose.yaml",
                  "hello/.d/binx", "docs/architecture.md", "x.github/y", "hello/.company-map.bak"):
            self.assertFalse(gate.is_gate_file(f), f)


class RealRunCmd(unittest.TestCase):
    """run_cmd itself, with real (local) processes: timeout and stop kill the whole group."""
    def test_timeout_kills_the_group(self):
        t0 = time.monotonic()
        with self.assertRaises(gate.Expired):
            gate.run_cmd(["sh", "-c", "sleep 30 & sleep 30"], None, gate.clean_env(), 0.5)
        self.assertLess(time.monotonic() - t0, 10)

    def test_stop_via_tick(self):
        old = gate.POLL; gate.POLL = 0.1; self.addCleanup(setattr, gate, "POLL", old)
        with self.assertRaises(gate.Stopped):
            gate.run_cmd(["sleep", "30"], None, gate.clean_env(), 20, tick=lambda: True)

    def test_exit_code_and_output(self):
        self.assertEqual(gate.run_cmd(["sh", "-c", "echo hi; echo err >&2; exit 4"], None, gate.clean_env(), 10),
                         (4, "hi\nerr\n"))

    def test_pwd_is_the_logical_cwd_through_a_symlink(self):
        d = os.path.realpath(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, d, True)
        os.makedirs(os.path.join(d, ".wt", "task", "proj")); os.makedirs(os.path.join(d, ".a"))
        link = os.path.join(d, ".a", "task"); os.symlink(os.path.join(d, ".wt", "task", "proj"), link)
        env = dict(gate.clean_env(), PWD="/somewhere/else")
        self.assertEqual(gate.run_cmd(["bash", "-c", 'echo "$PWD"'], link, env, 10), (0, link + "\n"))

    def test_kill_hook_is_used(self):
        killed = []
        def kill(p): killed.append(p.pid); gate.kill_group(p); return ""
        with self.assertRaises(gate.Expired):
            gate.run_cmd(["sleep", "30"], None, gate.clean_env(), 0.3, kill=kill)
        self.assertEqual(len(killed), 1)


def result(verdict, text=None, files=()):
    r = gate.Result(SHA); r.verdict = verdict; r.gate_files = list(files)
    if verdict == gate.FAIL: r.failed = gate.CheckFailed("proj$ .d/bin/cli verify", 1, "E   assert 1 == 2")
    if verdict == gate.COULD_NOT_RUN: r.why = "docker info failed (exit 1): no daemon"
    r.steps = [("proj$ .d/bin/cli verify", 1 if verdict == gate.FAIL else 0)]
    return r


class StubGate:
    """gate module stand-in for the Team Lead tests: returns queued Results."""
    PASS, FAIL, COULD_NOT_RUN, STOPPED = gate.PASS, gate.FAIL, gate.COULD_NOT_RUN, gate.STOPPED
    def __init__(self): self.results, self.runs = [], []
    def run_gate(self, root, pr, sha, **kw):
        self.runs.append(types.SimpleNamespace(root=root, pr=pr, sha=sha, **kw)); return self.results.pop(0)


class LoopWithGate(unittest.TestCase):
    def setUp(self):
        self.gh = FakeGitHub()
        self.answers, self.ran = [], []
        def fake_task(title, body, n=None, since=None):
            self.ran.append((title, body, n)); return self.answers.pop(0)
        for name, val in (("api", self.gh.api), ("do_task", fake_task), ("_me", None),
                          ("sync_main", lambda: types.SimpleNamespace(returncode=0, stderr=""))):
            self.patch(team_lead, name, val)
        self.stub = StubGate()
        fake_gate(self, self.stub)
        self.patch(team_lead, "pin_head", lambda pr: SHA)
        self.gh.add(2, "widget", pr=True, labels=("needs-review", "round-1"))
        self.gh.items[2]["head"] = SHA
        self.patch(team_lead, "_pass_checked", {})

    def patch(self, mod, name, val):
        old = getattr(mod, name); setattr(mod, name, val)
        self.addCleanup(setattr, mod, name, old)

    def poll(self, answer, *gate_results):
        self.answers.append(answer); self.stub.results += gate_results
        self.ran.clear(); team_lead.poll_once(); drain_security(self.gh)
        self.assertEqual((self.answers, self.stub.results), ([], []))

    def pr(self): return self.gh.items[2]

    def test_pass_for_human_with_the_sha(self):
        self.poll("PASS\nMap: unchanged", result(gate.PASS))
        self.assertIn(SHA, self.ran[0][1])                      # the review was told the pinned SHA
        self.assertEqual(self.stub.runs[0].sha, SHA)
        self.assertEqual(self.stub.runs[0].root, team_lead.ROOT)
        c = self.pr()["comments"]
        self.assertTrue(c[0].startswith("PASS"))
        self.assertTrue(c[1].startswith("team-lead: security pending %s (round 1)" % SHA))
        self.assertTrue(c[2].startswith("team-lead: security PASS " + SHA))
        self.assertTrue(c[3].startswith("team-lead: gate PASS " + SHA))
        self.assertIn("Automated review passed (round 1)", c[4]); self.assertIn("security review at " + SHA, c[4])
        self.assertIn("Map: unchanged", c[4]); self.assertNotIn(gate.APPROVAL, c[4])
        self.assertEqual(self.pr()["labels"], {"round-1", "for-human"})

    def test_review_fail_runs_no_gate(self):
        self.poll("FAIL\n- must-fix a.py:1")
        self.assertEqual(self.stub.runs, [])
        self.assertEqual(self.pr()["labels"], {"needs-rework", "round-2"})

    def test_gate_fail_reworks_and_rework_reads_the_gate_fail(self):
        self.poll("PASS\nlooks fine", result(gate.FAIL))
        c = self.pr()["comments"]
        self.assertEqual(len(c), 4)                             # review, security pending, security PASS, gate FAIL
        self.assertTrue(c[3].startswith("FAIL\nteam-lead: gate " + SHA), c[3])
        self.assertTrue(c[3].endswith(team_lead.REVIEW_MARK))
        self.assertNotIn("Ready for the Founder", "".join(c))
        self.assertEqual(self.pr()["labels"], {"needs-rework", "round-2"})
        self.poll("PASS\nfixed")
        title, body, _ = self.ran[0]
        self.assertEqual(title, "rework: 2 (round 2)")
        self.assertIn("assert 1 == 2", body); self.assertNotIn("looks fine", body)

    def test_gate_fail_comment_from_someone_else_does_not_count(self):
        self.poll("PASS\nlooks fine", result(gate.FAIL))
        self.pr()["comments"].append("FAIL\nteam-lead: gate fake\n" + team_lead.REVIEW_MARK)
        self.pr().setdefault("authors", {})[len(self.pr()["comments"]) - 1] = "mallory"
        self.poll("PASS\nfixed")
        self.assertIn("assert 1 == 2", self.ran[0][1]); self.assertNotIn("gate fake", self.ran[0][1])

    def test_three_round_cap_unchanged(self):
        self.pr()["labels"] = {"needs-review", "round-3"}
        self.poll("PASS", result(gate.FAIL))
        self.assertIn("still failing after 3 rounds", self.pr()["comments"][-1])
        self.assertEqual(self.pr()["labels"], {"round-3", "for-human"})

    def test_could_not_run_for_human_same_round(self):
        self.poll("PASS", result(gate.COULD_NOT_RUN))
        self.assertTrue(self.pr()["comments"][-1].startswith("team-lead: gate could not run at " + SHA))
        self.assertEqual(self.pr()["labels"], {"round-1", "for-human"})
        self.assertNotIn("Ready for the Founder", "".join(self.pr()["comments"]))

    def test_no_pinned_sha_could_not_run(self):
        self.patch(team_lead, "pin_head", lambda pr: None)
        self.poll("PASS")
        self.assertIn("security could not run: no pinned SHA", self.pr()["comments"][-1])
        self.assertEqual(self.stub.runs, [])
        self.assertEqual(self.pr()["labels"], {"round-1", "for-human"})

    def test_gate_code_not_on_clean_main_could_not_run(self):
        self.patch(team_lead, "load_gate", ORIG_LOAD_GATE)
        self.patch(team_lead, "on_clean_main", lambda paths=None: False)
        self.poll("PASS")
        self.assertIn("gate code is not a clean main", self.pr()["comments"][-1])
        self.assertEqual(self.pr()["labels"], {"round-1", "for-human"})

    def test_stale_sha_discarded_needs_review_same_round(self):
        for res in (result(gate.PASS), result(gate.FAIL), result(gate.COULD_NOT_RUN)):
            with self.subTest(res.verdict):
                self.pr()["labels"] = {"needs-review", "round-2"}; self.pr()["comments"].clear()
                self.pr()["head"] = SHA
                run_gate = self.stub.run_gate
                def moving(*a, **kw): self.pr()["head"] = NEW; return run_gate(*a, **kw)   # a push during the gate
                self.stub.run_gate = moving
                self.poll("PASS", res)
                self.stub.run_gate = run_gate
                c = self.pr()["comments"]
                self.assertIn("discarded", c[-1]); self.assertIn(NEW, c[-1])
                self.assertNotIn("Ready for the Founder", "".join(c)); self.assertFalse(any(x.startswith("FAIL") for x in c))
                self.assertEqual(self.pr()["labels"], {"needs-review", "round-2"})

    def test_stopped_for_human(self):
        self.poll("PASS", result(gate.STOPPED))
        self.assertIn("gate stopped on request", self.pr()["comments"][-1])
        self.assertEqual(self.pr()["labels"], {"round-1", "for-human"})

    def test_gate_files_for_human_with_the_approval_line(self):
        for f in (".company/gate.py", ".company/gate.json", ".company/team_lead.py", ".company/tools/map-check.sh", "p/.d/bin/cli",
                  "p/.company-map", ".github/workflows/x.yml"):
            with self.subTest(f):
                self.pr()["labels"] = {"needs-review", "round-1"}; self.pr()["comments"].clear()
                self.poll("PASS", result(gate.PASS, files=[f]))
                self.assertIn(gate.APPROVAL, self.pr()["comments"][-1]); self.assertIn(f, self.pr()["comments"][-1])
                self.assertIn("for-human", self.pr()["labels"])

    def test_heartbeat_and_stop_through_the_tick(self):
        self.patch(team_lead, "HEARTBEAT", 0)
        self.poll("PASS", result(gate.PASS))
        tick = self.stub.runs[0].tick
        self.assertIs(self.stub.runs[0].kill, team_lead.kill_group)
        self.assertFalse(tick())
        self.assertTrue(self.pr()["comments"][-1].startswith(team_lead.HEARTBEAT_TEXT))
        self.pr()["comments"].append("stop")                  # an old stop (before this run) doesn't count
        self.assertFalse(tick())
        team_lead.comment(2, "stop")
        self.assertTrue(tick())

    def test_review_issue_pass_hands_the_pr_to_the_security_step(self):
        self.gh.add(5, "review: 2 (round 2)")       # a review: issue on PR 2 (not the PR's own loop)
        self.pr()["labels"] = {"keep"}
        self.answers.append("PASS\nMap: unchanged")
        team_lead.run_issue(dict(self.gh.items[5], number=5))
        self.assertEqual(self.stub.runs, [])        # no gate yet: security first, on the PR
        self.assertEqual(self.pr()["labels"], {"keep", "needs-security", "round-2"})
        self.assertTrue(self.pr()["comments"][-1].startswith("team-lead: security pending %s (round 2)" % SHA))
        self.stub.results.append(result(gate.PASS)); drain_security(self.gh)
        self.assertEqual(self.stub.runs[0].sha, SHA)
        self.assertEqual(self.pr()["labels"], {"keep", "for-human", "round-2"})

    def test_usage_limit_on_the_review_runs_no_gate(self):
        def limited(title, body, n=None, since=None): raise team_lead.UsageLimited("You've hit your limit · resets 3pm (UTC)")
        self.patch(team_lead, "do_task", limited)
        self.patch(team_lead, "_pause", None)
        self.patch(team_lead, "hold_pause", lambda: None)     # no real waiting; the pause itself is tested elsewhere
        team_lead.poll_once()
        self.assertEqual(self.stub.runs, [])
        self.assertIsNotNone(team_lead._pause)
        self.assertEqual(self.pr()["labels"], {"needs-review", "round-1"})
        self.assertIn("team-lead:pause", self.pr()["comments"][-1])


class PushAfterGatePass(unittest.TestCase):
    """A for-human PR whose head moves after a gate PASS goes back to review in the same round: the Founder and the
    CTO merge only the SHA in the gate PASS comment, so a later commit must be reviewed and gated again."""
    setUp, patch, poll, pr = LoopWithGate.setUp, LoopWithGate.patch, LoopWithGate.poll, LoopWithGate.pr

    def passed(self, rnd=1):
        self.pr()["labels"] = {"needs-review", "round-%d" % rnd}
        self.poll("PASS\nMap: unchanged", result(gate.PASS))
        self.assertEqual(self.pr()["labels"], {"round-%d" % rnd, "for-human"})
        return len(self.pr()["comments"])

    def idle_poll(self):
        self.ran.clear(); team_lead.poll_once()
        self.assertEqual(self.ran, [])                          # no job runs in this poll

    def test_push_after_pass_rereviews_in_the_same_round_with_one_comment(self):
        n = self.passed(rnd=2)
        self.pr()["head"] = NEW
        self.idle_poll()
        c = self.pr()["comments"]
        self.assertEqual(len(c), n + 1)
        self.assertTrue(c[-1].startswith("team-lead: new commit after gate PASS; re-reviewing"), c[-1])
        self.assertIn(SHA, c[-1]); self.assertIn(NEW, c[-1])
        self.assertEqual(self.pr()["labels"], {"needs-review", "round-2"})
        self.patch(team_lead, "pin_head", lambda pr: NEW)
        self.poll("PASS\nMap: unchanged", result(gate.PASS))      # the next poll reviews and gates the new head
        self.assertEqual(self.stub.runs[-1].sha, NEW)
        self.assertEqual(sum("new commit after gate PASS" in x for x in self.pr()["comments"]), 1)
        self.assertEqual(self.pr()["labels"], {"round-2", "for-human"})

    def test_no_push_leaves_the_pr_unchanged(self):
        n = self.passed()
        for _ in range(3): self.idle_poll()
        self.assertEqual(len(self.pr()["comments"]), n)
        self.assertEqual(self.pr()["labels"], {"round-1", "for-human"})

    def test_unchanged_head_is_checked_with_one_call_per_poll(self):
        self.passed(); self.idle_poll()
        self.gh.calls.clear(); self.idle_poll()
        self.assertEqual([c for c in self.gh.calls if "/issues?" not in c[1]],
                         [("GET", "/repos/%s/pulls/2" % team_lead.REPO)])

    def test_other_for_human_endings_are_left_alone(self):
        for res, rnd in ((result(gate.COULD_NOT_RUN), 1), (result(gate.STOPPED), 1), (result(gate.FAIL), 3)):
            with self.subTest(res.verdict):
                team_lead._pass_checked.clear()
                self.pr()["labels"] = {"needs-review", "round-%d" % rnd}; self.pr()["comments"].clear(); self.pr()["head"] = SHA
                self.poll("PASS", res)
                self.assertIn("for-human", self.pr()["labels"])
                self.pr()["head"] = NEW; n = len(self.pr()["comments"]); labels = set(self.pr()["labels"])
                self.idle_poll()
                self.assertEqual((len(self.pr()["comments"]), self.pr()["labels"]), (n, labels))

    def test_gate_pass_comment_from_someone_else_does_not_count(self):
        self.pr()["labels"] = {"round-1", "for-human"}; self.pr()["head"] = NEW
        self.pr()["comments"].append("team-lead: gate PASS " + SHA)
        self.pr().setdefault("authors", {})[0] = "mallory"
        self.idle_poll()
        self.assertEqual(self.pr()["labels"], {"round-1", "for-human"})

    def test_older_pass_then_rereview_comment_is_not_a_pass(self):
        self.passed(); self.pr()["head"] = NEW; self.idle_poll()   # re-armed once
        self.pr()["labels"] = {"round-1", "for-human"}            # e.g. the Founder parks it again by hand
        self.pr()["head"] = "9" * 40
        n = len(self.pr()["comments"]); self.idle_poll()
        self.assertEqual(len(self.pr()["comments"]), n)
        self.assertEqual(self.pr()["labels"], {"round-1", "for-human"})


ORIG_LOAD_GATE = team_lead.load_gate


class EndToEnd(GateBase):
    """The Team Lead with the real gate module (fake subprocess): its result and the loop's labels."""
    def setUp(self):
        super().setUp()
        self.gh = FakeGitHub()
        for name, val in (("api", self.gh.api), ("_me", None), ("ROOT", self.root), ("pin_head", lambda pr: SHA),
                          ("security_review", lambda pr, sha, since: ("No high-confidence vulnerabilities found.", None)),
                          ("load_gate", lambda: gate), ("do_task", lambda t, b, n=None, since=None: "PASS\nMap: unchanged"),
                          ("sync_main", lambda: types.SimpleNamespace(returncode=0, stderr=""))):
            self.patch(team_lead, name, val)
        self.gh.add(2, "widget", pr=True, labels=("needs-review", "round-1")); self.gh.items[2]["head"] = SHA

    def test_pass(self):
        team_lead.poll_once(); drain_security(self.gh)
        c = self.gh.items[2]["comments"]
        self.assertTrue(c[3].startswith("team-lead: gate PASS " + SHA), c)
        self.assertEqual(self.gh.items[2]["labels"], {"round-1", "for-human"})
        self.assertEqual(self.sh.find("agent-task")[0].cwd, os.path.join(self.root, "proj"))

    def test_verify_fail(self):
        self.sh.on("cli verify", rc=1, out="FAILED tests/test_x.py::test_y")
        team_lead.poll_once(); drain_security(self.gh)
        self.assertIn("FAILED tests/test_x.py::test_y", team_lead.last_review(2))
        self.assertEqual(self.gh.items[2]["labels"], {"needs-rework", "round-2"})


class LoadGateFromMain(unittest.TestCase):
    """load_gate reads gate.py from the Team Lead's own checkout (ROOT/.company), after syncing main and checking
    gate.py, gate.json and tools/ match origin/main; a PR's copy is never imported."""
    def test_loads_this_checkouts_file_when_clean(self):
        old = (team_lead.sync_main, team_lead.on_clean_main); seen = []
        team_lead.sync_main = lambda: types.SimpleNamespace(returncode=0, stderr="")
        team_lead.on_clean_main = lambda paths=None: seen.append(paths) or True
        self.addCleanup(lambda: (setattr(team_lead, "sync_main", old[0]), setattr(team_lead, "on_clean_main", old[1])))
        g = ORIG_LOAD_GATE()
        self.assertEqual(os.path.realpath(g.__file__), os.path.realpath(os.path.join(team_lead.ROOT, team_lead.COMPANY_DIR, "gate.py")))
        self.assertEqual(seen, [team_lead.GATE_CODE])
        self.assertEqual(sorted(team_lead.GATE_CODE), [".company/gate.json", ".company/gate.py", ".company/tools/"])

    def test_refuses_when_sync_fails(self):
        old = team_lead.sync_main
        team_lead.sync_main = lambda: types.SimpleNamespace(returncode=1, stderr="x")
        self.addCleanup(setattr, team_lead, "sync_main", old)
        with self.assertRaises(RuntimeError): ORIG_LOAD_GATE()


if __name__ == "__main__":
    unittest.main()
