"""Issue status (GitHub preview field) is display only: In progress at start, In review once the answer,
timeout or error is posted; best-effort, never retried, never read to pick work, never fails a job.
Run: python3 -m unittest discover -s .company/tests"""
import io, os, sys, types, unittest, contextlib

os.environ.setdefault("GH_TOKEN", "test-token")
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import team_lead
from test_loop import FakeGitHub, architect_passed

REAL_API, REAL_MARK_DONE = team_lead.api, team_lead.mark_done


class Status(unittest.TestCase):
    def setUp(self):
        self.gh = FakeGitHub()
        self.answers, self.ran, self.seen = [], [], []
        def fake_task(title, body, n=None, since=None):
            self.ran.append(title)
            if n in self.gh.items and not self.gh.items[n]["pr"]: self.seen.append(self.gh.items[n]["status"])
            a = self.answers.pop(0)
            if isinstance(a, Exception): raise a
            return a
        self.patch(team_lead, "api", self.gh.api)
        self.patch(team_lead, "do_task", fake_task)
        self.patch(team_lead, "sync_main", lambda: types.SimpleNamespace(returncode=0, stderr=""))
        self.patch(team_lead, "_me", None)
        self.patch(team_lead, "_status_warned", False)
        self.err = io.StringIO()

    def patch(self, mod, name, val):
        old = getattr(mod, name); setattr(mod, name, val)
        self.addCleanup(setattr, mod, name, old)

    def poll(self, *answers):
        self.answers += list(answers)
        with contextlib.redirect_stderr(self.err): team_lead.poll_once()
        self.assertEqual(self.answers, [], "the queued answer was not used")

    def status_lines(self): return [l for l in self.err.getvalue().splitlines() if l.startswith("!! status")]
    def patches(self): return [c for c in self.gh.calls if c[0] == "PATCH"]

    # 1. start and end
    def test_start_sets_in_progress(self):
        self.gh.add(1, "verify: main")
        self.poll("PASS")
        self.assertEqual(self.seen, ["In progress"])           # set before the Engineer ran

    def test_start_is_before_sync_main(self):
        self.gh.add(1, "verify: main")
        at_sync = []
        self.patch(team_lead, "sync_main", lambda: at_sync.append(self.gh.items[1]["status"]) or types.SimpleNamespace(returncode=0, stderr=""))
        self.poll("PASS")
        self.assertEqual(at_sync, ["In progress"])

    def test_answer_sets_in_review_before_rocket(self):
        self.gh.add(1, "verify: main")
        self.poll("PASS")
        it = self.gh.items[1]
        self.assertEqual(it["statuses"], ["In progress", "In review"])
        self.assertEqual(it["reactions"], ["rocket"])
        calls = [c for c in self.gh.calls if c[0] in ("PATCH", "POST")]
        kinds = [("status" if m == "PATCH" else p.rsplit("/", 1)[1]) for m, p in calls]
        self.assertEqual(kinds, ["status", "comments", "status", "reactions"])   # answer, then status, then rocket

    def test_timeout_sets_in_review(self):
        self.gh.add(1, "implement: x", "do it")
        self.poll(team_lead.TaskTimedOut(61))
        it = self.gh.items[1]
        self.assertIn("timed out", it["comments"][-1])
        self.assertEqual(it["statuses"], ["In progress", "In review"])
        self.assertEqual(it["reactions"], ["rocket"])

    def test_job_failed_sets_in_review(self):
        self.gh.add(1, "verify: main")
        self.poll(RuntimeError("engine exploded"))
        it = self.gh.items[1]
        self.assertIn("team-lead error", it["comments"][-1])
        self.assertIn("for-human", it["labels"])
        self.assertEqual(it["statuses"], ["In progress", "In review"])
        self.assertEqual(it["reactions"], ["rocket"])

    def test_sync_failure_sets_in_review(self):
        self.gh.add(1, "verify: main")
        self.patch(team_lead, "sync_main", lambda: types.SimpleNamespace(returncode=1, stderr="diverged"))
        with contextlib.redirect_stderr(self.err): team_lead.poll_once()
        self.assertEqual(self.gh.items[1]["statuses"], ["In progress", "In review"])
        self.assertEqual(self.gh.items[1]["reactions"], ["rocket"])

    # 3. a human's final status wins
    def test_human_final_status_not_overwritten(self):
        for i, s in enumerate(("Done", "Not planned", "Duplicate"), 1):
            self.gh.add(i, "verify: main"); self.gh.items[i]["status"] = s
        self.poll("PASS", "PASS", "PASS")
        for i, s in enumerate(("Done", "Not planned", "Duplicate"), 1):
            self.assertEqual(self.gh.items[i]["status"], s)
            self.assertEqual(self.gh.items[i]["statuses"], [])
            self.assertEqual(self.gh.items[i]["reactions"], ["rocket"])   # the job still ran and was handled
        self.assertEqual(len(self.ran), 3)

    def test_human_done_during_run_not_overwritten(self):
        self.gh.add(1, "verify: main")
        def task(title, body, n=None, since=None):
            self.gh.items[1]["status"] = "Done"; return "team-lead: stopped on request after 3 minutes."
        self.patch(team_lead, "do_task", task)
        with contextlib.redirect_stderr(self.err): team_lead.poll_once()
        self.assertEqual(self.gh.items[1]["statuses"], ["In progress"])
        self.assertEqual(self.gh.items[1]["status"], "Done")

    def test_never_sets_done(self):
        self.assertFalse(team_lead.set_status(1, "Done"))
        self.assertEqual(self.patches(), [])

    # rocket stays the handled marker
    def test_crash_between_status_and_rocket_leaves_issue_eligible(self):
        self.gh.add(1, "verify: main")
        def crash(n): raise KeyboardInterrupt("power cut")
        self.patch(team_lead, "mark_done", crash)
        with self.assertRaises(KeyboardInterrupt): self.poll("PASS")
        self.assertEqual(self.gh.items[1]["status"], "In review")
        self.assertEqual(self.gh.items[1]["reactions"], [])
        team_lead.mark_done = REAL_MARK_DONE
        self.poll("PASS")                                     # next poll: runs again despite status In review
        self.assertEqual(self.ran, ["verify: main", "verify: main"])
        self.assertEqual(self.gh.items[1]["reactions"], ["rocket"])

    # 5. failure handling
    def test_200_without_status_is_failure_logged_once(self):
        self.gh.add(1, "verify: main"); self.gh.add(2, "verify: main")
        real = self.gh._api
        def no_status(path, method="GET", data=None):
            s, b = real(path, method, data)
            if method == "PATCH": b = {"state": "open"}
            return s, b
        self.gh._api = no_status
        self.poll("PASS", "PASS")
        self.assertEqual(len(self.status_lines()), 1, self.err.getvalue())
        self.assertEqual(len(self.patches()), 4)               # tried each time, logged once
        self.assertEqual(self.gh.items[2]["reactions"], ["rocket"])

    def test_wrong_or_non_dict_status_is_failure(self):
        real = self.gh._api
        for bad in ({"name": "Todo"}, "In progress", None, 7):
            self.gh.add(1, "x")
            self.gh._api = lambda path, method="GET", data=None, bad=bad: (200, {"status": bad}) if method == "PATCH" else real(path, method, data)
            with contextlib.redirect_stderr(self.err):
                self.assertFalse(team_lead.set_status(1, "In progress", None))
        self.assertEqual(len(self.status_lines()), 1)

    def test_status_patch_is_never_retried(self):
        self.patch(team_lead, "RETRY_WAIT", 0)
        sent = []
        def once(path, method="GET", data=None):
            sent.append(method); raise team_lead.GitHubError(502, method, path)
        self.patch(team_lead, "_api_once", once)
        self.patch(team_lead, "api", REAL_API)
        with contextlib.redirect_stderr(self.err):
            self.assertFalse(team_lead.set_status(1, "In review", "In progress"))
        self.assertEqual(sent, ["PATCH"])
        self.assertNotIn("PATCH", team_lead.IDEMPOTENT)

    def test_status_failure_never_fails_the_job(self):
        self.gh.add(1, "implement: x", "do it")
        self.gh.add(2, "widget", pr=True)
        architect_passed(self.gh, 1)
        self.gh.fail.append(("PATCH", r"/issues/\d+$"))
        self.poll("PASS\nhttps://github.com/%s/pull/2" % team_lead.REPO)
        it = self.gh.items[1]
        self.assertEqual(it["comments"][1:], ["PASS\nhttps://github.com/%s/pull/2" % team_lead.REPO])
        self.assertNotIn("for-human", it["labels"])
        self.assertEqual(it["reactions"], ["rocket"])
        self.assertEqual(self.gh.items[2]["labels"], {"needs-review", "round-1"})   # loop continues
        self.assertEqual(len(self.status_lines()), 1)

    def test_status_crash_of_any_kind_never_fails_the_job(self):
        self.gh.add(1, "verify: main")
        real = self.gh._api
        self.gh._api = lambda path, method="GET", data=None: (200, ["not", "a", "dict"]) if method == "PATCH" else real(path, method, data)
        self.poll("PASS")
        self.assertNotIn("for-human", self.gh.items[1]["labels"])
        self.assertEqual(self.gh.items[1]["reactions"], ["rocket"])

    # 2/4. picking is unchanged; PRs are out of scope
    def test_picking_ignores_status(self):
        for i, s in enumerate(("In progress", "In review", "Todo", None), 1):
            self.gh.add(i, "verify: %d" % i); self.gh.items[i]["status"] = s
        self.gh.add(5, "verify: 5"); self.gh.items[5]["status"] = "In progress"; self.gh.items[5]["reactions"] = ["rocket"]
        self.gh.add(6, "verify: 6", labels={"for-human"})
        self.poll("PASS", "PASS", "PASS", "PASS")
        self.assertEqual(self.ran, ["verify: 1", "verify: 2", "verify: 3", "verify: 4"])
        self.assertEqual(self.gh.items[5]["statuses"], [])
        self.assertEqual(self.gh.items[6]["statuses"], [])

    def test_picking_makes_no_status_calls(self):
        self.gh.add(1, "verify: main"); self.gh.items[1]["reactions"] = ["rocket"]
        self.gh.add(2, "widget", pr=True)
        self.poll()
        self.assertEqual([c[0] for c in self.gh.calls], ["GET", "GET"])   # list + rocket check, as before

    def test_pr_jobs_set_no_status(self):
        self.gh.add(2, "widget", pr=True, labels={"needs-review", "round-1"})
        self.poll("FAIL\n- must-fix: a.py:1")
        self.assertEqual(self.patches(), [])

    def test_no_api_version_header_pinned(self):
        src = open(team_lead.__file__).read()
        self.assertNotIn("X-GitHub-Api-Version", src)


if __name__ == "__main__":
    unittest.main()
