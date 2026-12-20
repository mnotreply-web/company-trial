"""Hitting the Claude usage limit is not a verdict: the Team Lead pauses until the reset, then retries the item.
(2026-12-05: three limit stops were counted as FAIL "verdict missing" and pushed a PR into a fake extra round.)
Fake Engineer output, fake clock (team_lead.now/sleep), no network, no real sleeping.
Run: python3 -m unittest discover -s .company/tests"""
import os, re, sys, types, unittest
from datetime import datetime, timedelta, timezone

os.environ.setdefault("GH_TOKEN", "test-token")
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import team_lead
from test_loop import FakeGitHub, architect_passed, fake_gate, drain_security

UTC = timezone.utc
T0 = datetime(2026, 12, 13, 10, 0, tzinfo=UTC)          # a Sunday
LIMIT = "You've hit your limit · resets 3pm (UTC)"       # -> 15:02 UTC the same day
TEXTS = {
    "5-hour":  "You've hit your 5-hour limit · resets 3pm (Europe/Berlin)",
    "weekly":  "You've hit your weekly limit · resets Dec 15, 9am (America/New_York)",
    "session": "You've hit your session limit · resets 11:30pm (UTC)",
    "extra":   "You're out of extra usage · resets 4pm (Asia/Tokyo)",
    "old":     "Claude AI usage limit reached|1765000000",
}


def marker(until, hit): return "<!-- team-lead:pause until=%s hit=%d -->" % (until.strftime("%Y-%m-%dT%H:%M:%SZ"), hit)


class Clock:
    """Fake UTC clock: sleep(s) moves it forward; on_sleep(clock) runs after each step (to post a `stop`, ...)."""
    def __init__(self, t):
        self.t, self.slept, self.on_sleep = t, [], None
    def now(self): return self.t
    def sleep(self, s):
        self.slept.append(s); self.t += timedelta(seconds=s)
        if self.on_sleep: self.on_sleep(self)


class Proc:
    """A finished fake `claude -p` run."""
    def __init__(self, out, err="", rc=0): self.out, self.err, self.returncode, self.pid = out, err, rc, 99999
    def communicate(self, timeout=None): return self.out, self.err
    def kill(self): raise AssertionError("run was killed")


class Base(unittest.TestCase):
    def setUp(self):
        self.gh = FakeGitHub()
        self.clock = Clock(T0)
        self.outputs, self.prompts = [], []      # queued Engineer stdout; prompts of every run
        def popen(cmd, **kw):
            self.prompts.append(cmd[2])
            o = self.outputs.pop(0)
            return Proc(*o) if isinstance(o, tuple) else Proc(o)
        for name, val in (("api", self.gh.api), ("_me", None), ("now", self.clock.now), ("sleep", self.clock.sleep),
                          ("sync_main", lambda: types.SimpleNamespace(returncode=0, stderr="")),
                          ("_pause", None), ("_retry", None), ("POLL", 15)):
            self.patch(team_lead, name, val)
        self.patch(team_lead.subprocess, "Popen", popen)
        self.gate = fake_gate(self)
        def no_real_sleep(s): raise AssertionError("real time.sleep(%r) called" % s)
        self.patch(team_lead.time, "sleep", no_real_sleep)

    def patch(self, mod, name, val):
        old = getattr(mod, name); setattr(mod, name, val)
        self.addCleanup(setattr, mod, name, old)

    def poll(self, *outputs):
        self.outputs += outputs
        team_lead.poll_once(); drain_security(self.gh)
        self.assertEqual(self.outputs, [], "a queued Engineer output was not used")

    def bodies(self, n): return self.gh.items[n]["comments"]
    def pauses(self, n): return [c for c in self.bodies(n) if "team-lead:pause" in c]


class Detection(Base):
    def test_limit_texts_are_detected(self):
        for name, text in TEXTS.items():
            with self.subTest(name):
                self.assertTrue(team_lead.usage_limit(text))
                self.outputs.append(text)
                with self.assertRaises(team_lead.UsageLimited): team_lead.do_task("verify: main", "")

    def test_5_hour_weekly_session_and_extra_usage_texts(self):
        for name in ("5-hour", "weekly", "session", "extra"):
            with self.subTest(name):
                self.outputs.append((TEXTS[name] + "\n", "", 1))
                with self.assertRaises(team_lead.UsageLimited) as cm: team_lead.do_task("x", "y")
                self.assertIn("resets", cm.exception.text)

    def test_limit_on_stderr_when_stdout_empty(self):
        self.outputs.append(("", LIMIT + "\n", 1))
        with self.assertRaises(team_lead.UsageLimited): team_lead.do_task("x", "y")

    def test_detection_ignores_exit_code(self):
        self.outputs.append((LIMIT, "", 0))
        with self.assertRaises(team_lead.UsageLimited): team_lead.do_task("x", "y")

    def test_twenty_line_answer_quoting_the_message_is_not_a_pause(self):
        ans = "\n".join(["FAIL", "- must-fix: a.py:1 the CLI printed:", LIMIT] + ["line %d" % i for i in range(17)])
        self.assertEqual(len(ans.splitlines()), 20)
        self.assertIsNone(team_lead.usage_limit(ans))
        self.gh.add(2, "w", pr=True, labels={"needs-review", "round-1"})
        self.poll(ans)
        self.assertEqual(self.pauses(2), [])
        self.assertEqual(self.gh.items[2]["labels"], {"needs-rework", "round-2"})

    def test_message_inside_a_sentence_is_not_a_limit(self):
        self.assertIsNone(team_lead.usage_limit("PASS\nnote: " + LIMIT))
        self.assertIsNone(team_lead.usage_limit("PASS"))
        self.assertIsNone(team_lead.usage_limit(""))


class ResetTime(unittest.TestCase):
    def at(self, text, t=T0): return team_lead.reset_at(text, t)

    def test_later_today_utc(self):
        self.assertEqual(self.at(LIMIT), datetime(2026, 12, 13, 15, 2, tzinfo=UTC))

    def test_earlier_today_means_tomorrow(self):
        self.assertEqual(self.at(LIMIT, T0.replace(hour=16)), datetime(2026, 12, 14, 15, 2, tzinfo=UTC))

    def test_non_utc_zone(self):
        self.assertEqual(self.at(TEXTS["5-hour"]), datetime(2026, 12, 13, 14, 2, tzinfo=UTC))   # Berlin = UTC+1 in Dec
        self.assertEqual(self.at("You've hit your limit · resets 11:30pm (America/New_York)"),
                         datetime(2026, 12, 14, 4, 32, tzinfo=UTC))                          # New York = UTC-5
        self.assertEqual(self.at(TEXTS["extra"]), datetime(2026, 12, 14, 7, 2, tzinfo=UTC))    # Tokyo 16:00 = 07:00 UTC

    def test_leading_date_and_weekday(self):
        self.assertEqual(self.at(TEXTS["weekly"]), datetime(2026, 12, 15, 14, 2, tzinfo=UTC))
        self.assertEqual(self.at("You've hit your weekly limit · resets Mon 9am (UTC)"), datetime(2026, 12, 14, 9, 2, tzinfo=UTC))

    def test_noon_and_midnight(self):
        self.assertEqual(self.at("You've hit your limit · resets 12pm (UTC)"), datetime(2026, 12, 13, 12, 2, tzinfo=UTC))
        self.assertEqual(self.at("You've hit your limit · resets 12am (UTC)"), datetime(2026, 12, 14, 0, 2, tzinfo=UTC))

    def test_unparseable_waits_30_min(self):
        half = T0 + timedelta(minutes=30)
        for text in ("You've hit your limit", "You've hit your limit · resets 3pm",          # no zone
                     "You've hit your limit · resets 3pm (Mars/Olympus)",                     # unknown zone
                     TEXTS["old"], "resets 13pm (UTC)",
                     "You've hit your limit · resets Dec 1, 9am (UTC)",                       # next one is in 2027
                     "You've hit your limit · resets Dec 31, 9am (UTC)"):                     # > 8 days away
            with self.subTest(text): self.assertEqual(self.at(text), half)


class Pause(Base):
    def test_limit_text_pauses_instead_of_failing(self):
        self.gh.add(1, "implement: widget", "make it")
        seen = []
        self.clock.on_sleep = lambda c: seen.append((list(self.bodies(1)), set(self.gh.items[1]["labels"]),
                                                     list(self.gh.items[1]["reactions"]), self.gh.items[1]["status"]))
        self.poll(LIMIT)
        it = self.gh.items[1]
        self.assertEqual(len(self.bodies(1)), 1)
        self.assertEqual(self.bodies(1)[0], "team-lead: paused, usage limit; retrying after 2026-12-13 15:02 UTC\n\n"
                                            "<!-- team-lead:pause until=2026-12-13T15:02:00Z hit=1 -->")
        self.assertFalse(any(c.startswith("FAIL") or "verdict missing" in c for c in self.bodies(1)))
        self.assertEqual(it["reactions"], [])
        self.assertNotIn("for-human", it["labels"])
        self.assertEqual(it["status"], "In progress")
        self.assertTrue(seen, "the pause did not wait")
        self.assertTrue(all(s == (seen[0][0], set(), [], "In progress") for s in seen))
        # the pause ended on time, in steps of at most POLL, and the item is queued for a retry
        self.assertGreaterEqual(self.clock.t, datetime(2026, 12, 13, 15, 2, tzinfo=UTC))
        self.assertLess(self.clock.t, datetime(2026, 12, 13, 15, 2, 16, tzinfo=UTC))
        self.assertTrue(all(0 <= s <= 15 for s in self.clock.slept))
        self.assertIsNone(team_lead._pause)
        self.assertEqual(team_lead._retry, 1)

    def test_pr_trigger_label_and_round_restored_before_pause_comment(self):
        self.gh.add(2, "w", pr=True, labels={"needs-rework", "round-2", "keep-me"})
        self.gh.items[2]["comments"].append("FAIL\n- must-fix: a.py:1\n\n" + team_lead.REVIEW_MARK)
        self.poll(TEXTS["session"])
        it = self.gh.items[2]
        self.assertEqual(it["labels"], {"needs-rework", "round-2", "keep-me"})
        self.assertEqual(len(self.pauses(2)), 1)
        self.assertEqual(len(self.bodies(2)), 2)
        self.assertEqual(it["reactions"], [])
        posts = [p for m, p in self.gh.calls if m == "POST"]
        self.assertTrue(posts[-2].endswith("/labels") and posts[-1].endswith("/comments"), posts)

    def test_review_limit_keeps_round(self):
        self.gh.add(2, "w", pr=True, labels={"needs-review", "round-3"})
        self.poll(LIMIT)
        self.assertEqual(self.gh.items[2]["labels"], {"needs-review", "round-3"})
        self.assertNotIn("for-human", self.gh.items[2]["labels"])

    def test_no_heartbeat_and_no_other_jobs_while_paused(self):
        self.gh.add(1, "verify: a")
        self.gh.add(3, "verify: b")
        self.poll(LIMIT)                                     # #1 pauses; #3 must not run during the pause
        self.assertEqual(len(self.prompts), 1)
        self.assertFalse(any("still working" in c for n in (1, 3) for c in self.bodies(n)))
        self.assertEqual(self.bodies(3), [])
        self.assertGreater(len(self.clock.slept), 100)       # it really waited ~5 h, in POLL steps

    def test_ends_on_time_after_the_mac_wakes(self):
        self.gh.add(1, "verify: a")
        def wake(c):
            if len(c.slept) == 1: c.t += timedelta(hours=9)   # the Mac slept through the reset
        self.clock.on_sleep = wake
        self.poll(LIMIT)
        self.assertEqual(len(self.clock.slept), 1)
        self.assertEqual(team_lead._retry, 1)

    def test_paused_item_retried_first(self):
        self.gh.add(7, "w", pr=True, labels={"needs-review", "round-1"})
        self.poll(LIMIT)
        self.gh.add(1, "verify: older")                       # an older item shows up during the pause
        self.prompts.clear()
        self.poll("PASS\nMap: unchanged", "PASS")
        self.assertIn("review: 7 (round 1)", self.prompts[0])
        self.assertIn("verify: older", self.prompts[1])
        self.assertIn("for-human", self.gh.items[7]["labels"])
        self.assertIsNone(team_lead._retry)

    def test_poll_returns_at_once_after_the_pause(self):
        self.gh.add(1, "verify: a")
        self.gh.add(3, "verify: b")
        self.poll(LIMIT)
        self.assertEqual(self.bodies(3), [])                 # the scan did not go on after the pause

    def test_retry_of_implement_asks_to_continue_the_branch(self):
        self.gh.add(1, "implement: widget", "make it")
        self.gh.add(9, "widget", pr=True)                     # the draft PR the retry continues
        architect_passed(self.gh, 1)
        self.poll(LIMIT)
        self.assertNotIn(team_lead.RETRY_HINT, self.prompts[0])
        self.poll("PASS\nhttps://github.com/%s/pull/9" % team_lead.REPO)
        self.assertIn(team_lead.RETRY_HINT, self.prompts[1])
        self.assertIn("make it", self.prompts[1])
        self.assertEqual(self.gh.items[1]["reactions"], ["rocket"])

    def test_retry_uses_current_title_and_body(self):
        self.gh.add(1, "implement: widget", "make it")
        self.poll(LIMIT)
        self.gh.items[1]["body"] = "make it blue"
        self.poll("PASS")
        self.assertIn("make it blue", self.prompts[1])

    def test_retried_item_dropped_if_closed_or_for_human(self):
        for change in ("closed", "for-human"):
            with self.subTest(change):
                self.gh.items.clear(); self.prompts.clear(); team_lead._retry = None
                self.gh.add(1, "verify: a")
                self.poll(LIMIT)
                if change == "closed": self.gh.items[1]["state"] = "closed"
                else: self.gh.items[1]["labels"].add("for-human")
                self.gh.add(3, "verify: b") if change == "for-human" else None
                self.poll(*(["PASS"] if change == "for-human" else []))
                self.assertEqual(len(self.pauses(1)), 1)
                self.assertFalse(any("verify: a" in p for p in self.prompts[1:]))
                self.assertIsNone(team_lead._retry)

    def test_three_hits_fail_for_human(self):
        self.gh.add(1, "implement: widget", "make it")
        self.poll(LIMIT); self.poll(LIMIT)
        self.assertEqual([re.search(r"hit=(\d)", c).group(1) for c in self.pauses(1)], ["1", "2"])
        self.assertEqual(self.gh.items[1]["reactions"], [])
        self.poll(LIMIT)
        it = self.gh.items[1]
        self.assertEqual(it["comments"][-1], "FAIL\nteam-lead: usage limit hit 3 times in a row")
        self.assertIn("for-human", it["labels"])
        self.assertEqual(it["reactions"], ["rocket"])
        self.assertEqual(len(self.pauses(1)), 2)
        self.assertIsNone(team_lead._pause)

    def test_three_hits_on_a_pr_put_no_trigger_back(self):
        self.gh.add(2, "w", pr=True, labels={"needs-review", "round-2"})
        self.poll(LIMIT); self.poll(LIMIT); self.poll(LIMIT)
        it = self.gh.items[2]
        self.assertEqual(it["labels"], {"for-human", "round-2"})
        self.assertEqual(it["comments"][-1], "FAIL\nteam-lead: usage limit hit 3 times in a row")
        self.assertEqual(it["reactions"], [])

    def test_heartbeats_do_not_reset_the_hit_count(self):
        self.gh.add(1, "implement: widget", "make it")
        self.gh.items[1]["comments"] += ["team-lead: still working (5 min).",
                                         "team-lead: paused\n\n" + marker(T0 - timedelta(minutes=5), 1),
                                         "team-lead: still working (5 min).",
                                         "team-lead: paused\n\n" + marker(T0 - timedelta(minutes=1), 2),
                                         "team-lead: still working (10 min)."]
        self.assertEqual(team_lead.pause_state(1)[1], 2)
        self.poll(LIMIT)
        self.assertEqual(self.gh.items[1]["comments"][-1], "FAIL\nteam-lead: usage limit hit 3 times in a row")
        self.assertIn("for-human", self.gh.items[1]["labels"])

    def test_asleep_notes_do_not_reset_the_hit_count(self):
        self.gh.add(1, "implement: widget", "make it")
        self.gh.items[1]["comments"] += ["team-lead: paused\n\n" + marker(T0 - timedelta(minutes=5), 1),
                                         "team-lead: host was asleep ~50 min; not counted toward the limit.",
                                         "team-lead: paused\n\n" + marker(T0 - timedelta(minutes=1), 2),
                                         "team-lead: host was asleep ~3 min; not counted toward the limit."]
        self.assertEqual(team_lead.pause_state(1)[1], 2)

    def test_heartbeat_interval_is_a_number(self):
        # #121 follow-up reused the name HEARTBEAT for the comment text and crashed every job past 5 min.
        self.assertIsInstance(team_lead.HEARTBEAT, int)
        self.assertTrue(team_lead.HEARTBEAT_TEXT.startswith("team-lead: still working"))

    def test_a_real_answer_resets_the_hit_count(self):
        self.gh.add(2, "w", pr=True, labels={"needs-review", "round-1"})
        self.poll(LIMIT); self.poll(LIMIT)
        self.poll("FAIL\n- must-fix: a.py:1")                 # round 1 answered -> rework round 2
        self.poll(LIMIT)
        self.assertTrue(self.pauses(2)[-1].endswith("hit=1 -->"))
        self.assertEqual(self.gh.items[2]["labels"], {"needs-rework", "round-2"})


class StopWhilePaused(Base):
    def stop_after(self, n, steps=3, closed=False):
        def hook(c):
            if len(c.slept) == steps:
                if closed: self.gh.items[n]["state"] = "closed"
                else:
                    self.gh.items[n]["comments"].append("stop")
                    self.gh.items[n].setdefault("authors", {})[len(self.gh.items[n]["comments"]) - 1] = "cto"
                    self.gh.items[n].setdefault("times", {})[len(self.gh.items[n]["comments"]) - 1] = team_lead.now_iso()
        self.clock.on_sleep = hook

    def test_stop_on_a_paused_pr(self):
        self.gh.add(2, "w", pr=True, labels={"needs-review", "round-1"})
        self.stop_after(2)
        self.poll(LIMIT)
        it = self.gh.items[2]
        self.assertEqual(it["comments"][-1], "team-lead: stopped while paused")
        self.assertEqual(it["labels"], {"round-1"})
        self.assertLess(len(self.clock.slept), 10)
        self.assertIsNone(team_lead._pause); self.assertIsNone(team_lead._retry)
        self.poll()                                           # nothing runs afterwards
        self.assertEqual(len(self.prompts), 1)

    def test_stop_on_a_paused_issue(self):
        self.gh.add(1, "verify: a")
        self.stop_after(1)
        self.poll(LIMIT)
        it = self.gh.items[1]
        self.assertEqual(it["comments"][-1], "team-lead: stopped while paused")
        self.assertEqual(it["reactions"], ["rocket"])
        self.poll()
        self.assertEqual(len(self.prompts), 1)

    def test_closed_while_paused(self):
        self.gh.add(1, "verify: a")
        self.stop_after(1, closed=True)
        self.poll(LIMIT)
        self.assertEqual(self.gh.items[1]["comments"][-1], "team-lead: stopped while paused")
        self.assertIsNone(team_lead._retry)

    def test_old_stop_before_the_pause_does_not_count(self):
        self.gh.add(1, "verify: a")
        self.gh.items[1]["comments"].append("stop")          # old, from before this run
        self.gh.items[1]["authors"] = {0: "cto"}
        self.poll(LIMIT)
        self.assertNotIn("team-lead: stopped while paused", self.bodies(1))
        self.assertEqual(team_lead._retry, 1)


class Restart(Base):
    def test_pause_restored_from_the_marker_after_a_restart(self):
        until = T0 + timedelta(hours=2)
        self.gh.add(1, "verify: older")                       # would run first if the pause were forgotten
        self.gh.add(2, "implement: widget", "make it")
        architect_passed(self.gh, 2)
        self.gh.items[2]["comments"] += ["team-lead: still working (5 min).",
                                         "team-lead: paused, usage limit; retrying after x UTC\n\n" + marker(until, 1)]
        team_lead.restore_pause()
        self.assertEqual(team_lead._pause["n"], 2)
        self.assertEqual(team_lead._pause["until"], until)
        self.poll()                                            # holds the pause, runs nothing
        self.assertEqual(self.prompts, [])
        self.assertGreaterEqual(self.clock.t, until)
        self.poll("PASS", "PASS")                              # paused item first, with the continue hint
        self.assertIn("implement: widget", self.prompts[0])
        self.assertIn(team_lead.RETRY_HINT, self.prompts[0])
        self.assertIn("verify: older", self.prompts[1])

    def test_expired_or_superseded_marker_does_not_pause(self):
        self.gh.add(1, "verify: a")
        self.gh.items[1]["comments"] += ["x\n\n" + marker(T0 - timedelta(minutes=1), 1)]
        self.gh.add(2, "verify: b")
        self.gh.items[2]["comments"] += ["x\n\n" + marker(T0 + timedelta(hours=1), 1), "team-lead: stopped while paused"]
        team_lead.restore_pause()
        self.assertIsNone(team_lead._pause)

    def test_marker_from_another_user_is_ignored(self):
        self.gh.add(1, "verify: a")
        self.gh.items[1]["comments"] += ["x\n\n" + marker(T0 + timedelta(hours=1), 1)]
        self.gh.items[1]["authors"] = {0: "mallory"}
        team_lead.restore_pause()
        self.assertIsNone(team_lead._pause)
        self.poll("PASS")
        self.assertEqual(self.gh.items[1]["reactions"], ["rocket"])

    def test_live_marker_checked_before_each_job(self):
        self.gh.add(1, "verify: a")
        self.gh.items[1]["comments"] += ["x\n\n" + marker(T0 + timedelta(hours=1), 1)]
        self.poll()                                            # no restore_pause call: the pre-job check catches it
        self.assertEqual(self.prompts, [])
        self.assertEqual(team_lead._retry, 1)


class NoReloadWhilePaused(Base):
    def setUp(self):
        super().setUp()
        self.execs = []
        self.patch(team_lead, "file_hash", lambda: "new")
        self.patch(team_lead, "_hash", "old")
        self.patch(team_lead, "on_clean_main", lambda: True)
        self.patch(team_lead, "checks_hash", lambda: "k")
        self.patch(team_lead, "_bad", set())
        self.patch(team_lead.subprocess, "run", lambda *a, **k: types.SimpleNamespace(returncode=0, stdout="", stderr=""))
        self.patch(team_lead.os, "execv", lambda exe, args: self.execs.append(exe))

    def test_no_reload_while_paused(self):
        team_lead._pause = {"n": 1, "until": T0 + timedelta(hours=1), "since": None, "trig": None}
        team_lead.maybe_reload()
        self.assertEqual(self.execs, [])

    def test_no_reload_between_pause_and_retry(self):
        self.gh.add(1, "verify: a")
        reloads = []
        self.clock.on_sleep = lambda c: (team_lead.maybe_reload(), reloads.append(len(self.execs)))
        self.poll(LIMIT)                                        # job() calls maybe_reload after the limit stop
        self.assertEqual(self.execs, [])
        team_lead.maybe_reload()                               # retry still pending
        self.assertEqual(self.execs, [])
        self.poll("PASS")                                      # retry done: reloads are allowed again
        self.assertEqual(len(self.execs), 1)


class NormalAnswersUnchanged(Base):
    def test_pass_and_fail(self):
        self.gh.add(2, "w", pr=True, labels={"needs-review", "round-1"})
        self.poll("FAIL\n- must-fix: a.py:1")
        self.assertEqual(self.gh.items[2]["labels"], {"needs-rework", "round-2"})
        self.poll("PASS\nfixed")
        self.assertEqual(self.gh.items[2]["labels"], {"needs-review", "round-2"})
        self.gh.add(1, "verify: main")
        self.poll("PASS\nMap: unchanged", "PASS")
        self.assertEqual(self.gh.items[1]["reactions"], ["rocket"])
        self.assertEqual(self.gh.items[2]["labels"], {"for-human", "round-2"})
        self.assertFalse(any("team-lead:pause" in c for n in (1, 2) for c in self.bodies(n)))
        self.assertIsNone(team_lead._pause); self.assertIsNone(team_lead._retry)
        self.assertEqual(self.clock.slept, [])


if __name__ == "__main__":
    unittest.main()
