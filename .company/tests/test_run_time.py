"""Limits count run time, not host sleep: a laptop that sleeps pauses the Team Lead's VM, and a wall clock counted
that pause as work (#140 and #138 were killed at "60 min" after ~17 real minutes, #142).
Both clocks are faked: run time is monotonic (stops during a pause), the wall clock keeps going.
Run: python3 -m unittest discover -s .company/tests"""
import os, sys, subprocess, unittest

os.environ.setdefault("GH_TOKEN", "test-token")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import team_lead

MIN = 60
ASLEEP = "team-lead: host was asleep ~%d min; not counted toward the limit."


class Clocks:
    """Fake (monotonic, wall). pause(s) moves only the wall clock, as a VM pause or host sleep does."""
    def __init__(self): self.mono, self.wall = 1000.0, 1.7e9
    def __call__(self): return self.mono, self.wall
    def run(self, s): self.mono += s; self.wall += s
    def pause(self, s): self.wall += s


class FakeProc:
    """A fake claude run: each communicate(timeout) lets `timeout` seconds of run time pass; it ends after `work`
    seconds of run time. `pauses` = {run second: pause seconds}, applied once that much run time has passed."""
    pid = -1
    def __init__(self, clocks, work, pauses=None):
        self.clocks, self.work, self.pauses, self.ran, self.returncode = clocks, work, dict(pauses or {}), 0.0, None
    def communicate(self, timeout=None):
        step = min(timeout, self.work - self.ran)
        self.clocks.run(step); self.ran += step
        for at in sorted(self.pauses):
            if self.ran >= at: self.clocks.pause(self.pauses.pop(at))
        if self.ran >= self.work:
            self.returncode = 0; return "ANSWER", ""
        raise subprocess.TimeoutExpired("claude", timeout)


class RunClaude(unittest.TestCase):
    def setUp(self):
        self.clocks, self.posted, self.killed = Clocks(), [], []
        for name, val in (("clocks", self.clocks), ("TIMEOUT", 60 * MIN), ("HEARTBEAT", 5 * MIN), ("POLL_CHILD", 30),
                          ("comment", lambda n, text: self.posted.append((n, text))),
                          ("stop_requested", lambda n, since=None: False),
                          ("kill_group", self.killed.append)):
            old = getattr(team_lead, name); setattr(team_lead, name, val); self.addCleanup(setattr, team_lead, name, old)

    def run_job(self, work, pauses=None):
        proc = FakeProc(self.clocks, work, pauses)
        old = subprocess.Popen; subprocess.Popen = lambda *a, **k: proc
        try: return team_lead.run_claude(["claude"], 7, None)
        finally: subprocess.Popen = old

    def texts(self): return [t for _, t in self.posted]

    def test_a_pause_inside_a_run_is_not_a_timeout(self):
        out, _, stopped = self.run_job(30 * MIN, {12 * MIN: 50 * MIN})
        self.assertEqual((out, stopped), ("ANSWER", None))
        self.assertEqual(self.killed, [])
        self.assertEqual(self.texts().count(ASLEEP % 50), 1, self.texts())
        self.assertEqual(sum("asleep" in t for t in self.texts()), 1)

    def test_heartbeats_every_5_run_minutes_and_report_run_minutes(self):
        self.run_job(30 * MIN, {12 * MIN: 50 * MIN})
        beats = [t for t in self.texts() if t.startswith(team_lead.HEARTBEAT_TEXT)]
        self.assertEqual(beats, [team_lead.HEARTBEAT_TEXT + " (%d min of run time)." % m for m in (5, 10, 15, 20, 25)])

    def test_a_real_61_min_run_still_times_out(self):
        with self.assertRaises(team_lead.TaskTimedOut) as cm: self.run_job(61 * MIN)
        self.assertEqual(cm.exception.mins, 60)
        self.assertIn("timed out after 60 min of run time (limit 60 min)", str(cm.exception))
        self.assertEqual(len(self.killed), 1)
        self.assertFalse(any("asleep" in t for t in self.texts()))

    def test_pause_then_real_overrun_still_times_out(self):
        with self.assertRaises(team_lead.TaskTimedOut) as cm: self.run_job(70 * MIN, {10 * MIN: 50 * MIN})
        self.assertEqual(cm.exception.mins, 60)
        self.assertEqual(self.texts().count(ASLEEP % 50), 1)

    def test_small_clock_drift_is_not_a_pause(self):
        self.run_job(20 * MIN, {5 * MIN: 90, 10 * MIN: 100})
        self.assertFalse(any("asleep" in t for t in self.texts()), self.texts())

    def test_a_failed_asleep_note_does_not_skip_the_stop_check(self):
        failed, checked = [], []
        def failing(n, text):
            if "asleep" in text: failed.append(self.clocks.mono); raise team_lead.GitHubError(502, "POST", "/comments")
            self.posted.append((n, text))
        def stop(n, since=None): checked.append(self.clocks.mono); return False
        team_lead.comment, team_lead.stop_requested = failing, stop
        out, _, stopped = self.run_job(5 * MIN, {MIN: 50 * MIN})
        self.assertEqual((out, stopped), ("ANSWER", None))
        self.assertEqual(len(failed), 1)
        self.assertIn(failed[0], checked)              # the stop check still ran on the tick the note failed

class GateTick(unittest.TestCase):
    """The gate's own 30 min limit is in gate.py (monotonic already); its heartbeats come from gate_tick."""
    def setUp(self):
        self.clocks, self.posted = Clocks(), []
        for name, val in (("clocks", self.clocks), ("HEARTBEAT", 5 * MIN),
                          ("comment", lambda n, text: self.posted.append(text)),
                          ("stop_requested", lambda n, since=None: False)):
            old = getattr(team_lead, name); setattr(team_lead, name, val); self.addCleanup(setattr, team_lead, name, old)

    def test_heartbeats_count_run_minutes_and_a_pause_posts_once(self):
        tick = team_lead.gate_tick(9, None)
        for i in range(1, 21):                        # 20 run-minutes, ticking every 30 s
            for _ in range(2):
                self.clocks.run(30)
                if i == 7 and _ == 0: self.clocks.pause(40 * MIN)
                self.assertFalse(tick())
        self.assertEqual(self.posted.count(ASLEEP % 40), 1, self.posted)
        beats = [t for t in self.posted if t.startswith(team_lead.HEARTBEAT_TEXT)]
        self.assertEqual(beats, [team_lead.HEARTBEAT_TEXT + " (gate, %d min of run time)." % m for m in (5, 10, 15, 20)])


class RealClocks(unittest.TestCase):
    def test_clocks_are_monotonic_and_wall(self):
        import time
        mono, wall = team_lead.clocks()
        self.assertLess(abs(mono - time.monotonic()), 5)
        self.assertLess(abs(wall - time.time()), 5)


if __name__ == "__main__":
    unittest.main()
