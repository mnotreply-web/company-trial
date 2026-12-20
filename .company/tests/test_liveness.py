"""One Team Lead per GitHub repo (not per machine), and liveness: an idle Team Lead keeps one comment on the open
cto-log issue, edited in place at most every 10 minutes; best-effort.
Run: python3 -m unittest discover -s .company/tests"""
import io, os, shutil, subprocess, sys, tempfile, unittest, contextlib

os.environ.setdefault("GH_TOKEN", "test-token")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import team_lead

HOLD = ("import fcntl, sys, time\nf = open(sys.argv[1], 'a+')\nfcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
        "f.seek(0); f.truncate(); f.write('4242'); f.flush()\nprint('held', flush=True)\ntime.sleep(30)\n")


class OnePerRepo(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.dir, True)
        old = team_lead.LOCK_DIR; team_lead.LOCK_DIR = os.path.join(self.dir, "locks")
        self.addCleanup(setattr, team_lead, "LOCK_DIR", old)
        self.addCleanup(self.release)

    def release(self):
        if team_lead._lock: team_lead._lock.close(); team_lead._lock = None

    def hold(self, repo):
        """Another process (another Team Lead) holding the lock for `repo`."""
        os.makedirs(team_lead.LOCK_DIR, exist_ok=True)
        p = subprocess.Popen([sys.executable, "-c", HOLD, team_lead.lock_path(repo)], stdout=subprocess.PIPE, text=True)
        self.addCleanup(p.wait); self.addCleanup(p.kill)
        self.assertEqual(p.stdout.readline().strip(), "held")

    def test_same_repo_is_refused(self):
        self.hold("acme/widgets")
        self.assertEqual(team_lead.take_lock("acme/widgets"), "4242")
        self.assertEqual(team_lead.take_lock("ACME/Widgets"), "4242")     # GitHub names are case-insensitive

    def test_other_repo_starts(self):
        self.hold("acme/widgets")
        self.assertIsNone(team_lead.take_lock("acme/gadgets"))

    def test_free_lock_is_taken_and_holds_our_pid(self):
        self.assertIsNone(team_lead.take_lock("acme/widgets"))
        with open(team_lead.lock_path("acme/widgets")) as f: self.assertEqual(f.read(), str(os.getpid()))

    def test_lock_is_released_when_the_holder_exits(self):
        os.makedirs(team_lead.LOCK_DIR)
        subprocess.run([sys.executable, "-c", HOLD.replace("time.sleep(30)", ""), team_lead.lock_path("a/b")],
                       capture_output=True, check=True)
        self.assertIsNone(team_lead.take_lock("a/b"))

    def test_main_refuses_a_second_team_lead_for_the_same_repo(self):
        self.hold(team_lead.REPO or "x/y")
        old = team_lead.REPO; team_lead.REPO = team_lead.REPO or "x/y"
        self.addCleanup(setattr, team_lead, "REPO", old)
        with self.assertRaises(SystemExit) as e: team_lead.main()
        self.assertIn("4242", str(e.exception)); self.assertIn(team_lead.REPO, str(e.exception))

    def test_lock_fd_is_not_inherited_by_jobs_or_reload(self):
        self.assertIsNone(team_lead.take_lock("acme/widgets"))
        self.assertFalse(os.get_inheritable(team_lead._lock.fileno()))   # exec (reload) frees it; the new code retakes it


class FakeGH:
    def __init__(self, cto_log=7, comments=()):
        self.cto_log, self.comments, self.calls, self.fail = cto_log, list(comments), [], False

    def api(self, path, method="GET", data=None):
        self.calls.append((method, path, data))
        if self.fail: raise team_lead.GitHubError(502, method, path)
        if path == "/user": return 200, {"login": "tl"}
        if "labels=cto-log" in path: return 200, ([{"number": self.cto_log}] if self.cto_log else [])
        if method == "GET" and "/comments" in path: return 200, (self.comments if "page=1" in path else [])
        if method == "POST":
            self.comments.append({"id": 100 + len(self.comments), "body": data["body"], "user": {"login": "tl"}})
            return 201, self.comments[-1]
        if method == "PATCH":
            cid = int(path.rsplit("/", 1)[1])
            next(c for c in self.comments if c["id"] == cid)["body"] = data["body"]; return 200, {}
        raise AssertionError(path)

    def writes(self): return [c for c in self.calls if c[0] in ("POST", "PATCH")]


class Alive(unittest.TestCase):
    def setUp(self):
        self.t = [1000.0]
        self.gh = FakeGH()
        for name, val in (("api", self.gh.api), ("_me", None), ("_alive", {}), ("clocks", lambda: (self.t[0], 0.0)),
                          ("head_sha", lambda: "0123456789abcdef"),
                          ("now", lambda: team_lead.datetime(2026, 12, 20, 9, 5, tzinfo=team_lead.UTC))):
            old = getattr(team_lead, name); setattr(team_lead, name, val); self.addCleanup(setattr, team_lead, name, old)
        self.err = io.StringIO()

    def beat(self):
        with contextlib.redirect_stderr(self.err): team_lead.alive()

    def test_first_beat_posts_one_comment(self):
        self.beat()
        self.assertEqual(self.gh.writes(), [("POST", "/repos/%s/issues/7/comments" % team_lead.REPO,
                         {"body": "team-lead: alive, 01234567 on main, last poll 2026-12-20 09:05 UTC"})])

    def test_edits_in_place_at_most_every_10_minutes(self):
        self.beat(); self.t[0] += 599; self.beat()
        self.assertEqual(len(self.gh.writes()), 1)
        self.t[0] += 1; self.beat(); self.t[0] += 600; self.beat()
        self.assertEqual([c[0] for c in self.gh.writes()], ["POST", "PATCH", "PATCH"])
        self.assertEqual(len(self.gh.comments), 1)

    def test_after_a_restart_edits_its_own_old_comment(self):
        self.gh.comments = [{"id": 5, "body": "team-lead: alive, aaaaaaaa on main, last poll x", "user": {"login": "other"}},
                            {"id": 6, "body": "team-lead: alive, bbbbbbbb on main, last poll x", "user": {"login": "tl"}}]
        self.beat()
        self.assertEqual([(m, p) for m, p, _ in self.gh.writes()], [("PATCH", "/repos/%s/issues/comments/6" % team_lead.REPO)])
        self.assertTrue(self.gh.comments[0]["body"].startswith("team-lead: alive, aaaa"))   # never someone else's

    def test_no_open_cto_log_no_comment(self):
        self.gh.cto_log = None
        self.beat()
        self.assertEqual(self.gh.writes(), [])

    def test_failure_is_one_log_line_never_a_stop(self):
        self.gh.fail = True
        self.beat()
        self.assertEqual(len([l for l in self.err.getvalue().splitlines() if l.startswith("!! alive")]), 1)
        self.gh.fail = False; self.beat()
        self.assertEqual(self.gh.writes(), [])          # still waits 10 minutes after a failed try
        self.t[0] += 600; self.beat()
        self.assertEqual(len(self.gh.writes()), 1)

    def test_main_loop_beats_only_when_not_paused(self):
        beats = []
        old = team_lead.alive; team_lead.alive = lambda: beats.append(1)
        self.addCleanup(setattr, team_lead, "alive", old)
        for p, want in ((None, 1), (object(), 0)):
            beats.clear()
            old_p = team_lead._pause; team_lead._pause = p
            try: team_lead.idle_tick()
            finally: team_lead._pause = old_p
            self.assertEqual(len(beats), want)


if __name__ == "__main__":
    unittest.main()


class MapDescribesIt(unittest.TestCase):
    """docs/architecture.md (the map) describes the per-repo lock and the alive comment, not a machine-wide check."""
    def setUp(self):
        path = os.path.join(os.path.dirname(__file__), "..", "..", "docs", "architecture.md")
        if not os.path.exists(path): self.skipTest("no docs/architecture.md (the bare company template)")
        self.text = open(path).read()

    def test_lock_per_repo(self):
        self.assertIn("~/.cache/company-team-lead/", self.text)
        self.assertIn("one per GitHub repo", self.text)

    def test_alive_comment(self):
        self.assertIn("team-lead: alive", self.text)
        self.assertIn("cto-log", self.text)
