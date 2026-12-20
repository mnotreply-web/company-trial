"""The Team Lead reloads itself (os.execv, same PID) when team_lead.py changes, between jobs only.
Run: python3 -m unittest discover -s .company/tests"""
import os, sys, types, unittest

os.environ.setdefault("GH_TOKEN", "test-token")
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import team_lead
from test_loop import FakeGitHub


class Reload(unittest.TestCase):
    def setUp(self):
        self.gh = FakeGitHub()
        self.opened = []                  # issues the Team Lead opened: (title, labels)
        api = self.gh.api
        def fake_api(path, method="GET", data=None):
            if path == "/repos/%s/issues" % team_lead.REPO and method == "POST":
                n = 900 + len(self.opened)
                self.opened.append((data["title"], data.get("labels", [])))
                self.gh.add(n, data["title"], data.get("body", ""), labels=data.get("labels", []))
                return 201, {"number": n}
            return api(path, method, data)
        self.patch(team_lead, "api", fake_api)
        self.patch(team_lead, "_me", None)
        self.patch(team_lead, "sync_main", lambda: types.SimpleNamespace(returncode=0, stderr=""))
        self.hash = "old"
        self.patch(team_lead, "file_hash", lambda: self.hash)
        self.tests_hash = "t1"
        self.patch(team_lead, "checks_hash", lambda: self.hash + "+" + self.tests_hash)
        self.patch(team_lead, "_hash", "old")
        self.patch(team_lead, "_bad", set())
        self.execs, self.checks, self.fail_check = [], [], None
        self.branch, self.dirty, self.untracked = "main", False, ""
        self.patch(team_lead.os, "execv", lambda exe, args: self.execs.append((exe, list(args))))
        self.cwds = []
        def fake_run(cmd, **kw):
            self.checks.append(cmd); self.cwds.append(kw.get("cwd"))
            ok = lambda out="": types.SimpleNamespace(returncode=0, stdout=out, stderr="")
            if cmd[:3] == ["git", "rev-parse", "--abbrev-ref"]: return ok(self.branch + "\n")
            if cmd[:2] == ["git", "rev-parse"]: return ok("abc1234\n")
            if cmd[:2] == ["git", "diff"]: return types.SimpleNamespace(returncode=1 if self.dirty else 0, stdout="", stderr="")
            if cmd[:2] == ["git", "status"]: return ok(self.untracked)
            bad = self.fail_check is not None and self.fail_check in cmd
            return types.SimpleNamespace(returncode=1 if bad else 0, stdout="",
                                         stderr="FAIL: test_x\nAssertionError: boom\n" if bad else "")
        self.patch(team_lead.subprocess, "run", fake_run)

    def patch(self, mod, name, val):
        old = getattr(mod, name); setattr(mod, name, val)
        self.addCleanup(setattr, mod, name, old)

    def test_job_leaving_pr_branch_checked_out_never_execs(self):
        self.gh.add(1, "review: 86")
        def fake_task(title, body, n=None, since=None):
            self.branch = "pr86"; self.hash = "pr-code"    # the job left a PR branch with its own team_lead.py
            return "FAIL"
        self.patch(team_lead, "do_task", fake_task)
        team_lead.poll_once()
        self.assertEqual(self.execs, [])
        self.assertFalse(any(c[0] == sys.executable for c in self.checks), "ran the branch's tests")
        self.assertEqual(self.opened, [])

    def test_clean_main_check_covers_the_company_code_and_tests(self):
        self.hash = "new"
        team_lead.maybe_reload()
        diff = next(c for c in self.checks if c[:2] == ["git", "diff"])
        status = next(c for c in self.checks if c[:2] == ["git", "status"])
        for c in (diff, status):
            self.assertEqual(c[c.index("--", 2) + 1:], [".company/team_lead.py", ".company/tests/"])

    def test_uncommitted_edit_on_main_never_execs(self):
        self.hash = "edited"; self.dirty = True
        team_lead.maybe_reload()
        self.assertEqual((self.execs, self.opened), ([], []))

    def test_untracked_test_file_on_main_never_execs(self):
        self.hash = "new"; self.untracked = "?? .company/tests/test_evil.py\n"
        team_lead.maybe_reload()
        self.assertEqual((self.execs, self.opened), ([], []))

    def test_unchanged_does_nothing(self):
        team_lead.maybe_reload()
        self.assertEqual((self.execs, self.checks, self.opened), ([], [], []))

    def test_changed_and_good_execs_same_interpreter_and_args(self):
        self.hash = "new"
        team_lead.maybe_reload()
        checks = [c for c in self.checks if c[0] == sys.executable]
        self.assertEqual(checks, [[sys.executable, "-m", "py_compile", ".company/team_lead.py"],
                                  [sys.executable, "-m", "unittest", "discover", "-s", ".company/tests"]])
        self.assertEqual(set(self.cwds), {team_lead.ROOT})            # git and checks run from the repo root
        self.assertEqual(self.execs, [(sys.executable, list(sys.orig_argv))])
        self.assertEqual(self.opened, [])

    def test_changed_and_bad_keeps_old_code_and_tells_max_once(self):
        self.hash = "new"; self.fail_check = "unittest"
        team_lead.maybe_reload()
        self.assertEqual(self.execs, [])
        self.assertEqual(len(self.opened), 1)
        self.assertIn("for-human", self.opened[0][1])
        n = 900
        self.assertEqual(len(self.gh.items[n]["comments"]), 1)
        self.assertIn("AssertionError: boom", self.gh.items[n]["comments"][0])
        # the same bad hash is never retried
        self.checks.clear()
        team_lead.maybe_reload()
        self.assertEqual((self.execs, [c for c in self.checks if c[0] == sys.executable], len(self.opened)), ([], [], 1))

    def test_fix_that_only_touches_tests_is_retried(self):
        self.hash = "new"; self.fail_check = "unittest"
        team_lead.maybe_reload()
        self.assertEqual((self.execs, len(self.opened)), ([], 1))
        self.fail_check = None; self.tests_hash = "t2"        # a merge fixes only tests/
        team_lead.maybe_reload()
        self.assertEqual(len(self.execs), 1)

    def test_bad_compile_skips_tests(self):
        self.hash = "new"; self.fail_check = "py_compile"
        team_lead.maybe_reload()
        self.assertEqual(self.execs, [])
        self.assertFalse(any("unittest" in c for c in self.checks))
        self.assertEqual(len(self.opened), 1)

    def test_no_reload_while_a_job_runs(self):
        self.gh.add(1, "do something")
        seen = []
        def fake_task(title, body, n=None, since=None):
            self.hash = "new"             # team_lead.py changes mid-job (the job's sync pulled a merge)
            team_lead.maybe_reload()        # even if asked, it must not exec mid-job
            seen.append(list(self.execs)); return "PASS"
        self.patch(team_lead, "do_task", fake_task)
        team_lead.poll_once()
        self.assertEqual(seen, [[]], "exec ran during the job")
        self.assertEqual(self.gh.items[1]["comments"], ["PASS"])      # the job finished and answered first
        self.assertEqual(len(self.execs), 1)                            # then it reloaded, between jobs


class IdleSync(unittest.TestCase):
    def setUp(self):
        self.cmds, self.branch, self.fail = [], "main", False
        def fake_run(cmd, **kw):
            self.cmds.append(cmd)
            if cmd[:2] == ["git", "rev-parse"]: return types.SimpleNamespace(returncode=0, stdout=self.branch + "\n", stderr="")
            return types.SimpleNamespace(returncode=1 if self.fail else 0, stdout="", stderr="fatal: not ff" if self.fail else "")
        old = team_lead.subprocess.run; team_lead.subprocess.run = fake_run
        self.addCleanup(setattr, team_lead.subprocess, "run", old)
        self.addCleanup(setattr, team_lead, "_idle_err", None)

    def test_never_switches_branch(self):
        self.branch = "my-feature"
        self.assertTrue(team_lead.sync_idle().returncode)
        self.assertFalse(any("checkout" in str(c) for c in self.cmds))
        self.assertEqual(len(self.cmds), 1)               # only looked at HEAD

    def test_on_main_fast_forwards_without_checkout(self):
        self.assertEqual(team_lead.sync_idle().returncode, 0)
        self.assertIn("merge --ff-only", self.cmds[-1])
        self.assertNotIn("checkout", self.cmds[-1])

    def test_failure_is_logged_once(self):
        import io, contextlib
        self.fail = True
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            team_lead.sync_idle(); team_lead.sync_idle()
        self.assertEqual(err.getvalue().count("not ff"), 1)


if __name__ == "__main__":
    unittest.main()
