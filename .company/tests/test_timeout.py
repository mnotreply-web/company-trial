"""The 1-hour task limit is enforced: the whole process group dies at the limit (#90 ran 137 min).
Run: python3 -m unittest discover -s .company/tests"""
import os, sys, time, tempfile, unittest
from unittest import mock

os.environ.setdefault("GH_TOKEN", "test-token")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import team_lead
from test_loop import FakeGitHub


def alive(pid):
    try: os.kill(pid, 0)
    except ProcessLookupError: return False
    try:                                   # a zombie is dead for our purposes
        with open("/proc/%d/stat" % pid) as f: return f.read().split(")")[-1].split()[0] != "Z"
    except OSError: return True


class FakeLongChild(unittest.TestCase):
    """A fake `claude` that starts a grandchild holding the output pipe and both ignore SIGTERM."""
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.pidfile = os.path.join(self.tmp, "grandchild.pid")
        script = os.path.join(self.tmp, "claude")
        with open(script, "w") as f:
            f.write("#!/bin/sh\ntrap '' TERM\n(trap '' TERM; sleep 600) &\necho $! > %s\nsleep 600\n" % self.pidfile)
        os.chmod(script, 0o755)
        old_path = os.environ["PATH"]; os.environ["PATH"] = self.tmp + os.pathsep + old_path
        self.addCleanup(os.environ.__setitem__, "PATH", old_path)
        for name, val in (("TIMEOUT", 2), ("POLL_CHILD", 0.2), ("KILL_GRACE", 1)):
            old = getattr(team_lead, name); setattr(team_lead, name, val); self.addCleanup(setattr, team_lead, name, old)

    def grandchild(self):
        for _ in range(50):
            if os.path.exists(self.pidfile) and open(self.pidfile).read().strip(): return int(open(self.pidfile).read())
            time.sleep(0.1)
        self.fail("fake claude never started its grandchild")

    def test_killed_at_the_limit_with_its_grandchildren(self):
        t0 = time.monotonic()                # run time: a host sleep mid-test must not count (#154)
        with self.assertRaises(team_lead.TaskTimedOut) as cm: team_lead.do_task("x", "y")
        took = time.monotonic() - t0
        self.assertLess(took, 2 + 1 + 3, "did not stop near the limit (took %.1fs)" % took)
        self.assertGreaterEqual(took, 2)
        gc = self.grandchild()
        for _ in range(20):
            if not alive(gc): break
            time.sleep(0.1)
        self.assertFalse(alive(gc), "grandchild %d survived the limit" % gc)
        self.assertIn("timed out after", str(cm.exception))

    def test_wall_clock_jump_does_not_fail_the_limit(self):
        """#154: the Mac slept during the test run, so wall time read ~1006 s while the kill came on time.
        Fake the wall clock jumping +1000 s mid-run (monotonic unchanged): the limit and the elapsed check hold."""
        real_time, calls = time.time, [0]
        def jumping_wall():
            calls[0] += 1
            return real_time() + (1000 if calls[0] > 1 else 0)
        with mock.patch("time.time", jumping_wall):
            t0 = time.monotonic()
            with self.assertRaises(team_lead.TaskTimedOut): team_lead.do_task("x", "y")
            took = time.monotonic() - t0
        self.assertGreater(calls[0], 1, "the wall clock never jumped")
        self.assertLess(took, 2 + 1 + 3, "did not stop near the limit (took %.1fs)" % took)
        self.assertGreaterEqual(took, 2)

    def test_stop_kills_the_group_too(self):
        old = team_lead.stop_requested; team_lead.stop_requested = lambda n, since=None: True
        self.addCleanup(setattr, team_lead, "stop_requested", old)
        team_lead.TIMEOUT = 60
        self.assertIn("stopped on request", team_lead.do_task("x", "y", 5))
        gc = self.grandchild()
        for _ in range(20):
            if not alive(gc): break
            time.sleep(0.1)
        self.assertFalse(alive(gc), "grandchild %d survived the stop" % gc)


class TimeoutGoesToMax(unittest.TestCase):
    def setUp(self):
        self.gh = FakeGitHub()
        for mod, name, val in ((team_lead, "api", self.gh.api), (team_lead, "_me", None),
                               (team_lead, "sync_main", lambda: type("P", (), {"returncode": 0, "stderr": ""})())):
            old = getattr(mod, name); setattr(mod, name, val); self.addCleanup(setattr, mod, name, old)
        def slow(*a, **k): raise team_lead.TaskTimedOut(61)
        old = team_lead.do_task; team_lead.do_task = slow; self.addCleanup(setattr, team_lead, "do_task", old)

    def test_issue(self):
        self.gh.add(1, "implement: x", "do it")
        team_lead.poll_once()
        it = self.gh.items[1]
        self.assertIn("timed out after 61 min", it["comments"][-1])
        self.assertTrue(it["comments"][-1].startswith("FAIL"))
        self.assertIn("for-human", it["labels"])
        self.assertIn("rocket", it["reactions"])
        self.assertFalse(any("verdict missing" in c for c in it["comments"]))

    def test_pr_review_does_not_start_a_rework(self):
        self.gh.add(2, "widget", pr=True, labels=("needs-review", "round-1"))
        team_lead.poll_once()
        it = self.gh.items[2]
        self.assertIn("timed out after 61 min", it["comments"][-1])
        self.assertIn("for-human", it["labels"])
        self.assertNotIn("needs-rework", it["labels"])
        self.assertFalse(any("verdict missing" in c for c in it["comments"]))


if __name__ == "__main__":
    unittest.main()
