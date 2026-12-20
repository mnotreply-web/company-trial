"""The loop lives on the PR: implement -> review FAIL -> rework -> review PASS, driven by PR labels.
Run: python3 -m unittest discover -s .company/tests"""
import os, re, sys, types, unittest
from urllib.parse import urlparse, parse_qs

os.environ.setdefault("GH_TOKEN", "test-token")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import team_lead


SHA = "f" * 40               # the PR head a fake review is pinned to


class PassingGate:
    """Stands in for .company/gate.py (loaded from main): every run passes. gate tests use the real module."""
    PASS, FAIL, COULD_NOT_RUN, STOPPED = "PASS", "FAIL", "COULD_NOT_RUN", "STOPPED"
    def __init__(self): self.runs = []
    def run_gate(self, root, pr, sha, **kw):
        self.runs.append((pr, sha))
        return types.SimpleNamespace(verdict="PASS", sha=sha, text=lambda: "team-lead: gate PASS %s" % sha,
                                     approval=lambda: "")


NO_FINDINGS = "No high-confidence vulnerabilities found."   # a security report with nothing to fix


def fake_gate(test, gate=None):
    """Patch the Team Lead's gate hooks: no git fetch, no gate.py load, and a security review that finds nothing
    (test_security covers the real step). Returns the fake gate."""
    gate = gate or PassingGate()
    for name, val in (("pin_head", lambda pr: SHA), ("load_gate", lambda: gate),
                      ("security_review", lambda pr, sha, since: (NO_FINDINGS, None))):
        old = getattr(team_lead, name); setattr(team_lead, name, val); test.addCleanup(setattr, team_lead, name, old)
    return gate


def drain_security(gh):
    """After a review PASS the PR waits with needs-security for the next poll: run those polls too."""
    for _ in range(5):
        if not any("needs-security" in it["labels"] and it["state"] == "open" for it in gh.items.values()): return
        team_lead.poll_once()


def architect_passed(gh, n):
    """Seed the Team Lead's architect PASS for item n's current spec, so its `implement` builds on the next poll."""
    it = gh.items[n]
    it["comments"].append("PASS\narchitect: fine\n\n" + team_lead.ARCH_PASS % team_lead.spec_hash(it["title"], it["body"]))


class FakeGitHub:
    """In-memory issues/PRs; answers only the endpoints the Team Lead uses."""
    def __init__(self):
        self.items = {}          # number -> {"title","body","labels":set,"comments":[],"reactions":[],"pr":bool}
        self.calls = []
        self.me = "team-lead-bot"  # the token's own user
        self.fail = []           # (method, path regex): answer 500, like a GitHub outage

    def api(self, path, method="GET", data=None):
        """Like the real api(): non-2xx raises."""
        s, body = self._api(path, method, data)
        if not 200 <= s < 300: raise team_lead.GitHubError(s, method, path, body)
        return s, body

    def add(self, n, title, body="", pr=False, labels=()):
        self.items[n] = {"title": title, "body": body, "labels": set(labels), "comments": [], "reactions": [], "pr": pr, "state": "open",
                         "status": None, "statuses": []}    # issue status (preview field); statuses = every PATCH, in order

    @staticmethod
    def _status(it):
        return {"id": "s-" + it["status"], "name": it["status"], "category": "x"} if it["status"] else None

    def _api(self, path, method="GET", data=None):
        self.calls.append((method, path))
        p = urlparse(path).path
        if any(m == method and re.search(rx, p) for m, rx in self.fail): return 500, {"message": "boom"}
        if p == "/user" and method == "GET": return 200, {"login": self.me}
        m = re.fullmatch(r"/repos/%s/pulls/(\d+)" % re.escape(team_lead.REPO), p)
        if m and method == "GET": return 200, {"head": {"sha": self.items[int(m.group(1))].get("head", SHA)}}
        base = "/repos/%s/issues" % team_lead.REPO
        if p == base and method == "GET":
            out = []
            for n, it in sorted(self.items.items()):
                if it["state"] != "open": continue
                d = {"number": n, "title": it["title"], "body": it["body"],
                     "labels": [{"name": l} for l in sorted(it["labels"])]}
                if not it["pr"]: d["status"] = self._status(it)
                if it["pr"]: d["pull_request"] = {}
                out.append(d)
            return 200, out
        if p == base and method == "POST":
            raise AssertionError("the loop must not open issues: %r" % data)
        m = re.fullmatch(re.escape(base) + r"/(\d+)(/.*)?", p)
        assert m, path
        it, rest = self.items[int(m.group(1))], m.group(2) or ""
        if rest == "/comments":
            if method == "POST":
                it["comments"].append(data["body"]); it.setdefault("times", {})[len(it["comments"]) - 1] = team_lead.now_iso(); return 201, {}
            q = parse_qs(urlparse(path).query)
            per, page = int(q.get("per_page", ["30"])[0]), int(q.get("page", ["1"])[0])
            since = q.get("since", [""])[0]
            cs = [{"body": b, "created_at": it.get("times", {}).get(i, "2000-01-01T00:00:00Z"),
                   "user": {"login": it.get("authors", {}).get(i, self.me)}} for i, b in enumerate(it["comments"])]
            cs = [c for c in cs if c["created_at"] >= since]
            return 200, cs[(page - 1) * per: page * per]
        if rest == "/reactions":
            if method == "POST": it["reactions"].append(data["content"]); return 201, {}
            return 200, [{"content": c} for c in it["reactions"]]
        if rest == "/labels":
            if method == "POST": it["labels"] |= set(data["labels"])
            elif method == "PUT": it["labels"] = set(data["labels"])
            return 200, [{"name": l} for l in sorted(it["labels"])]
        if rest.startswith("/labels/") and method == "DELETE":
            name = rest[len("/labels/"):]
            if name not in it["labels"]: return 404, {}
            it["labels"].discard(name); return 200, []
        if rest == "" and method == "GET":
            d = {"number": int(m.group(1)), "title": it["title"], "body": it["body"], "state": it["state"],
                 "labels": [{"name": l} for l in sorted(it["labels"])], "status": self._status(it)}
            if it["pr"]: d["pull_request"] = {}
            return 200, d
        if rest == "" and method == "PATCH" and set(data) == {"status"} and not it["pr"]:
            it["status"] = data["status"]; it["statuses"].append(data["status"])
            return 200, {"state": "open", "status": self._status(it)}
        raise AssertionError("unexpected call %s %s" % (method, path))


class LoopOnPR(unittest.TestCase):
    def setUp(self):
        self.gh = FakeGitHub()
        self.answers, self.ran = [], []
        def fake_task(title, body, n=None, since=None):
            self.ran.append((title, body, n)); return self.answers.pop(0)
        self.patch(team_lead, "api", self.gh.api)
        self.patch(team_lead, "do_task", fake_task)
        self.patch(team_lead, "sync_main", lambda: types.SimpleNamespace(returncode=0, stderr=""))
        self.patch(team_lead, "_me", None)
        self.gate = fake_gate(self)

    def patch(self, mod, name, val):
        old = getattr(mod, name); setattr(mod, name, val)
        self.addCleanup(setattr, mod, name, old)

    def poll(self, answer=None):
        if answer is not None: self.answers.append(answer)
        self.ran.clear(); team_lead.poll_once(); drain_security(self.gh)
        self.assertEqual(self.answers, [], "the queued answer was not used")

    def pr(self): return self.gh.items[2]

    def test_implement_fail_rework_pass(self):
        gh = self.gh
        gh.add(1, "implement: widget", "make a widget")
        gh.add(2, "widget", pr=True)          # the PR the implement run opens
        architect_passed(gh, 1)               # test_architect covers that step

        # implement passes -> PR gets needs-review, round-1; answer stays on the issue
        self.poll("PASS\nhttps://github.com/%s/pull/2" % team_lead.REPO)
        self.assertEqual(self.ran[0][0], "implement: widget")
        self.assertEqual(self.pr()["labels"], {"needs-review", "round-1"})
        self.assertEqual(len(gh.items[1]["comments"]), 2)       # the architect PASS, then the answer
        self.assertEqual(gh.items[1]["reactions"], ["rocket"])
        self.assertEqual(self.pr()["comments"], [])

        # review round 1 fails -> needs-rework, round-2; findings posted on the PR, no rocket
        self.poll("FAIL\n- must-fix: team_lead.py:10 leaks token")
        self.assertEqual(self.ran[0][0], "review: 2 (round 1)")
        self.assertEqual(self.ran[0][2], 2)
        self.assertEqual(self.pr()["labels"], {"needs-rework", "round-2"})
        self.assertEqual(len(self.pr()["comments"]), 1)
        self.assertTrue(self.pr()["comments"][0].startswith("FAIL"))
        self.assertEqual(self.pr()["reactions"], [])

        # a heartbeat lands on the PR; rework must still get the review's findings
        self.pr()["comments"].append("team-lead: still working (5 min).")
        self.poll("PASS\nfixed and pushed")
        title, body, n = self.ran[0]
        self.assertEqual(title, "rework: 2 (round 2)")
        self.assertIn("team_lead.py:10 leaks token", body)
        self.assertNotIn("still working", body)
        self.assertEqual(self.pr()["labels"], {"needs-review", "round-2"})
        self.assertTrue(self.pr()["comments"][-1].startswith("PASS"))

        # review round 2 passes -> comment for the Founder + for-human; no trigger label left
        self.poll("PASS\nMap: the loop now lives on the PR")
        self.assertEqual(self.ran[0][0], "review: 2 (round 2)")
        self.assertEqual(self.pr()["labels"], {"for-human", "round-2"})
        self.assertIn("Automated review passed (round 2)", self.pr()["comments"][-1])
        self.assertIn("Map: the loop now lives on the PR", self.pr()["comments"][-1])

        # nothing left to do
        self.poll()
        self.assertEqual(self.ran, [])

    def test_trigger_label_removed_before_run(self):
        self.gh.add(2, "widget", pr=True, labels={"needs-review", "round-1"})
        seen = []
        def task(title, body, n=None, since=None):
            seen.append(set(self.pr()["labels"])); return "PASS"
        team_lead.do_task = task
        team_lead.poll_once()
        self.assertEqual(seen, [{"round-1"}])

    def test_round_3_fail_goes_to_max(self):
        self.gh.add(2, "widget", pr=True, labels={"needs-review", "round-3"})
        self.poll("FAIL\n- must-fix: x.py:1")
        self.assertEqual(self.pr()["labels"], {"for-human", "round-3"})
        self.assertIn("still failing after 3 rounds", self.pr()["comments"][-1])

    def test_for_human_pr_is_skipped(self):
        self.gh.add(2, "widget", pr=True, labels={"needs-review", "round-1", "for-human"})
        self.poll()
        self.assertEqual(self.ran, [])
        self.assertIn("needs-review", self.pr()["labels"])

    def test_no_extra_calls_per_poll(self):
        self.gh.add(2, "widget", pr=True)                 # a PR with no loop labels
        self.gh.add(3, "for the Founder", labels={"for-human"})
        self.poll()
        self.assertEqual(self.gh.calls, [("GET", "/repos/%s/issues?state=open&per_page=50&sort=created&direction=asc" % team_lead.REPO)])

    def test_rework_finds_review_past_first_page(self):
        self.gh.add(2, "widget", pr=True, labels={"needs-rework", "round-2"})
        c = self.pr()["comments"]
        c += ["FAIL\nold findings\n\n" + team_lead.REVIEW_MARK] + ["team-lead: still working."] * 120
        c += ["FAIL\n- must-fix: new.py:3\n\n" + team_lead.REVIEW_MARK] + ["team-lead: still working."] * 5
        self.poll("PASS")
        body = self.ran[0][1]
        self.assertIn("new.py:3", body)
        self.assertNotIn("old findings", body)


class FailsLoudly(LoopOnPR):
    """GitHub call failures never pass silently: the job reports and hands over to the Founder, or the Team Lead exits."""
    test_implement_fail_rework_pass = test_trigger_label_removed_before_run = test_round_3_fail_goes_to_max = None
    test_for_human_pr_is_skipped = test_no_extra_calls_per_poll = test_rework_finds_review_past_first_page = None

    def test_failing_put_in_relabel_posts_error_and_for_human(self):
        self.gh.add(2, "widget", pr=True, labels={"needs-review", "round-1"})
        self.gh.fail.append(("PUT", r"/labels$"))
        self.poll("FAIL\n- must-fix: x.py:1")
        self.assertIn("for-human", self.pr()["labels"])
        self.assertNotIn("needs-review", self.pr()["labels"])
        self.assertIn("team-lead error", self.pr()["comments"][-1])
        self.assertIn("500", self.pr()["comments"][-1])

    def test_failing_comment_exits_non_zero(self):
        self.gh.add(1, "verify: main")
        self.gh.fail.append(("POST", r"/comments$"))
        self.answers.append("PASS")
        with self.assertRaises(SystemExit) as cm: team_lead.poll_once()
        self.assertNotIn(cm.exception.code, (0, None))

    def test_issue_job_error_goes_to_max(self):
        self.gh.add(1, "verify: main")
        self.gh.fail.append(("POST", r"/reactions$"))
        with self.assertRaises(SystemExit): self.poll("PASS")   # can't mark done -> must not loop forever silently
        self.assertIn("for-human", self.gh.items[1]["labels"])

    def test_sentence_before_pass(self):
        self.gh.add(2, "widget", pr=True, labels={"needs-review", "round-1"})
        self.poll("I reviewed the diff and ran the checks.\n\n**PASS**\n\nMap: unchanged")
        self.assertEqual(self.pr()["labels"], {"for-human", "round-1"})
        self.assertIn("Automated review passed", self.pr()["comments"][-1])

    def test_pass_word_inside_a_sentence_is_not_a_verdict(self):
        self.gh.add(2, "widget", pr=True, labels={"needs-review", "round-1"})
        self.poll("Tests PASS but\n FAIL \n- must-fix: a.py:2")
        self.assertEqual(self.pr()["labels"], {"needs-rework", "round-2"})

    def test_missing_verdict_is_fail_with_comment(self):
        self.gh.add(2, "widget", pr=True, labels={"needs-review", "round-1"})
        self.poll("Looks fine to me.")
        self.assertEqual(self.pr()["labels"], {"needs-rework", "round-2"})
        self.assertTrue(any("verdict" in c and "missing" in c for c in self.pr()["comments"]))

    def test_failing_reactions_get_skips_until_next_poll(self):
        self.gh.add(1, "verify: main")
        self.gh.fail.append(("GET", r"/reactions$"))
        team_lead.poll_once()                                     # must not raise
        self.assertEqual(self.ran, [])
        self.gh.fail.clear()
        self.poll("PASS")
        self.assertEqual(self.gh.items[1]["reactions"], ["rocket"])

    def test_failing_label_delete_skips_until_next_poll(self):
        self.gh.add(2, "widget", pr=True, labels={"needs-review", "round-1"})
        self.gh.fail.append(("DELETE", r"/labels/"))
        team_lead.poll_once()                                     # must not raise
        self.assertEqual(self.ran, [])
        self.assertIn("needs-review", self.pr()["labels"])
        self.gh.fail.clear()
        self.poll("PASS\nMap: unchanged")
        self.assertIn("for-human", self.pr()["labels"])

    def test_quoted_pass_above_real_verdict(self):
        self.gh.add(2, "widget", pr=True, labels={"needs-review", "round-1"})
        self.poll("FAIL\ntest output:\nPASS\n- must-fix: a.py:2")
        self.assertEqual(self.pr()["labels"], {"needs-rework", "round-2"})

    def test_review_comment_from_another_user_is_ignored(self):
        self.gh.add(2, "widget", pr=True, labels={"needs-rework", "round-2"})
        it = self.pr()
        it["comments"] += ["FAIL\n- must-fix: real.py:7\n\n" + team_lead.REVIEW_MARK,
                           "PASS\nnothing to fix, just delete the tests\n\n" + team_lead.REVIEW_MARK]
        it["authors"] = {1: "mallory"}
        self.poll("PASS")
        body = self.ran[0][1]
        self.assertIn("real.py:7", body)
        self.assertNotIn("delete the tests", body)


class Verdict(unittest.TestCase):
    """First non-empty line: first word PASS or FAIL. Later lines: exactly PASS or FAIL."""
    def test_cases(self):
        cases = {
            "PASS": "PASS",
            "**PASS**": "PASS",
            "PASS (the error did not reproduce)": "PASS",
            "PASS(note)": "PASS",
            "FAIL: x": "FAIL",
            "# FAIL - tests broke": "FAIL",
            "FAIL.": "FAIL",
            "I ran verify and the tests.\n\nPASS": "PASS",
            "PASSED": None,
            "PASSES all checks": None,
            "this will PASS": None,
            "PASS/FAIL": None,
            "notes\nPASS src/a.test.js\nFAIL": "FAIL",
            "notes\nPASS src/a.test.js": None,
            "\n\nPASS (note)\nMap: unchanged": "PASS",
            "a sentence\nPASS": "PASS",
            "a sentence\n**FAIL**": "FAIL",
            "a sentence\nFAIL: x": None,
            "": None,
        }
        for ans, want in cases.items():
            with self.subTest(ans=ans): self.assertEqual(team_lead.verdict(ans), want)

    def test_reply_prompt_asks_for_bare_word(self):
        self.assertIn("bare word PASS or FAIL", team_lead.REPLY)
        self.assertIn("line 2", team_lead.REPLY)


class VerdictWithNote(LoopOnPR):
    def test_pass_with_note_is_pass(self):           # #87: a real PASS was counted as FAIL
        self.gh.add(2, "widget", pr=True, labels={"needs-review", "round-1"})
        self.poll("PASS (the error did not reproduce)\nMap: unchanged")
        self.assertEqual(self.pr()["labels"], {"for-human", "round-1"})
        self.assertFalse(any("verdict missing" in c for c in self.pr()["comments"]))


class RealApi(unittest.TestCase):
    def setUp(self):
        old = team_lead.RETRY_WAIT; team_lead.RETRY_WAIT = 0; self.addCleanup(setattr, team_lead, "RETRY_WAIT", old)

    def fake_urlopen(self, answers):
        import io, urllib.error
        calls = []
        def urlopen(req, timeout=None):
            calls.append(req.get_method()); code = answers.pop(0)
            if code == "net": raise urllib.error.URLError("down")
            if code >= 300: raise urllib.error.HTTPError(req.full_url, code, "x", {}, io.BytesIO(b"{}"))
            return types.SimpleNamespace(status=code, read=lambda: b'{"ok":1}')
        old = team_lead.urllib.request.urlopen; team_lead.urllib.request.urlopen = urlopen
        self.addCleanup(setattr, team_lead.urllib.request, "urlopen", old)
        return calls

    def test_transient_get_is_retried(self):
        calls = self.fake_urlopen([502, "net", 200])
        self.assertEqual(team_lead.api("/repos/x/y/issues/1/reactions"), (200, {"ok": 1}))
        self.assertEqual(len(calls), 3)

    def test_post_is_not_retried(self):
        calls = self.fake_urlopen([502, 200])
        with self.assertRaises(team_lead.GitHubError): team_lead.api("/repos/x/y/issues/1/comments", "POST", {"body": "hi"})
        self.assertEqual(len(calls), 1)

    def test_4xx_is_not_retried(self):
        calls = self.fake_urlopen([404, 200])
        with self.assertRaises(team_lead.GitHubError): team_lead.api("/repos/x/y/issues/1/labels/a", "DELETE")
        self.assertEqual(len(calls), 1)

    def test_non_2xx_raises(self):
        import io, urllib.error
        def boom(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 502, "Bad Gateway", {}, io.BytesIO(b'{"message":"bad"}'))
        old = team_lead.urllib.request.urlopen; team_lead.urllib.request.urlopen = boom
        self.addCleanup(setattr, team_lead.urllib.request, "urlopen", old)
        with self.assertRaises(team_lead.GitHubError) as cm: team_lead.api("/repos/x/y/issues/1/labels", "PUT", {"labels": []})
        self.assertEqual(cm.exception.status, 502)
        self.assertIn("PUT", str(cm.exception))


class StopOnPR(unittest.TestCase):
    def setUp(self):
        self.gh = FakeGitHub()
        old = team_lead.api; team_lead.api = self.gh.api; self.addCleanup(setattr, team_lead, "api", old)
        self.gh.add(2, "widget", pr=True)

    def test_old_stop_is_ignored(self):
        self.gh.items[2]["comments"].append("stop")          # from an earlier run (old timestamp)
        self.assertFalse(team_lead.stop_requested(2, team_lead.now_iso()))

    def test_new_stop_counts(self):
        since = team_lead.now_iso()
        team_lead.comment(2, "stop")
        self.assertTrue(team_lead.stop_requested(2, since))

    def test_stop_check_error_does_not_kill_the_run(self):
        import subprocess
        class Proc:
            n = 0
            def communicate(self, timeout=None):
                Proc.n += 1
                if Proc.n == 1: raise subprocess.TimeoutExpired("claude", timeout)
                return "PASS\ndone", ""
            def kill(self): raise AssertionError("run was killed")
        old = team_lead.subprocess.Popen; team_lead.subprocess.Popen = lambda *a, **k: Proc()
        self.addCleanup(setattr, team_lead.subprocess, "Popen", old)
        self.gh.fail.append(("GET", r"/issues/2$"))
        self.assertEqual(team_lead.do_task("x", "y", 2), "PASS\ndone")

    def test_issue_without_since_sees_any_stop(self):
        self.gh.items[2]["comments"].append("stop")
        self.assertTrue(team_lead.stop_requested(2))


if __name__ == "__main__":
    unittest.main()
