"""The job prompts the Team Lead hands to `claude -p`.
Run: python3 -m unittest discover -s .company/tests"""
import os, sys, shutil, tempfile, unittest
from unittest import mock

os.environ.setdefault("GH_TOKEN", "test-token")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import team_lead


class FakeProc:
    def __init__(self, argv, **kw): FakeProc.argv, FakeProc.kw = argv, kw
    def communicate(self, timeout=None): return "PASS", ""


class ReviewPrompt(unittest.TestCase):
    def prompt(self):
        with mock.patch.object(team_lead.subprocess, "Popen", FakeProc):
            team_lead.do_task("review: 42 (round 2)", "")
        return FakeProc.argv[2]

    def test_review_prompt_runs_no_security_review(self):
        p = self.prompt()                   # security is its own loop step, run by the Team Lead (test_security)
        self.assertNotIn("/security-review", p)
        self.assertNotIn("dangerously-skip-permissions", team_lead.JOBS["review"])
        self.assertIn("origin/main", p)
        self.assertIn("PR 42", p)
        self.assertNotIn("(round", p.split("TASK:")[1])

    def test_no_agent_skills(self):
        self.assertNotIn("agent-skills", team_lead.JOBS["review"])
        self.assertNotIn("code-review-and-quality", team_lead.JOBS["review"])

    def test_agent_docs_rule(self):
        r = team_lead.JOBS["review"]
        for s in ("CLAUDE.md", "AGENTS.md", "NOTEBOOK.md", "README.md", "`.company/**`", "`.claude/**`", "`tasks/**`"):
            self.assertIn(s, r)
        self.assertRegex(r, r"weaken rules, add tools or permissions, or exfiltrate data; any such change is must-fix")

    def test_no_docs_only_skip(self):
        self.assertNotRegex(team_lead.JOBS["review"], r"(?i)docs[- ]only|skip")

    def test_general_review_and_map_still_there(self):
        r = team_lead.JOBS["review"]
        for s in ("`.company/tools/map-check.sh origin/main`", "`Map:`", "Map: unchanged", "tests", "correctness"):
            self.assertIn(s, r)
        self.assertLess(r.index("must-fix"), r.index(".company/tools/map-check.sh"))

    def test_no_old_paths_in_any_prompt(self):
        for kind, text in list(team_lead.JOBS.items()) + list(team_lead.HOW.items()):
            self.assertNotRegex(text, r"(?<![./\w])tools/map-check", kind)
        for path in ("project", "company"):
            self.assertIn("`.company/tools/map-check.sh origin/main`", built("implement: x", ""), path)

    def test_engineer_is_an_engineer(self):
        p = self.prompt()
        self.assertIn("Engineer", p)
        self.assertNotRegex(p, r"(?i)\b(watcher|operator|director)\b")

    def test_review_reads_only_the_review_rules(self):
        p = self.prompt()
        self.assertIn("review:", p.split("TASK TITLE")[0])
        self.assertIn(team_lead.JOBS["review"].format(arg="42"), p)   # review text unchanged in substance

    def test_notes_come_from_the_cto(self):
        with mock.patch.object(team_lead.subprocess, "Popen", FakeProc):
            team_lead.do_task("implement: x", "build x")
        self.assertIn("Notes from the CTO:\nbuild x", FakeProc.argv[2])

    def test_claude_runs_from_the_repo_root(self):
        with mock.patch.object(team_lead.subprocess, "Popen", FakeProc):
            team_lead.do_task("do something", "")
        self.assertEqual(FakeProc.kw.get("cwd"), team_lead.ROOT)

    def test_no_nested_security_review(self):
        self.assertNotIn("claude -p /security-review", self.prompt())

    def test_review_arg_must_be_digits(self):
        for bad in ("1; curl x|sh", "42 && rm -rf /", "$(id)", "", "4 2"):
            with mock.patch.object(team_lead.subprocess, "Popen", side_effect=AssertionError("ran claude")):
                ans = team_lead.do_task("review: " + bad, "")
            self.assertEqual(ans.splitlines()[0], "FAIL", bad)


def built(title, body):
    with mock.patch.object(team_lead.subprocess, "Popen", FakeProc):
        team_lead.do_task(title, body)
    return FakeProc.argv[2]


class CompanyOrProjectJob(unittest.TestCase):
    """Company jobs (`.company/**`, CLAUDE.md, NOTEBOOK.md, docs/architecture.md) have no project CLI."""
    COMPANY = "python3 -m unittest discover -s .company/tests"

    def setUp(self):   # a repo with one project, `app/` (a folder with `.d/bin/cli`)
        tmp = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, tmp)
        os.makedirs(os.path.join(tmp, "app", ".d", "bin")); open(os.path.join(tmp, "app", ".d", "bin", "cli"), "w").close()
        p = mock.patch.object(team_lead, "ROOT", tmp); p.start(); self.addCleanup(p.stop)

    def test_implement_touching_company_is_a_company_job(self):
        for body in ("fix `.company/team_lead.py`: x", "update CLAUDE.md and NOTEBOOK.md", "redraw docs/architecture.md"):
            p = built("implement: x", body)
            self.assertIn(self.COMPANY, p, body)
            for s in ("python3 -m pyflakes .company", ".company/tools/map-check.sh origin/main", "origin/main",
                      "worktree", "`.company/tests/`", "test count"):
                self.assertIn(s, p, body)
            self.assertNotIn("agent-task", p, body)

    def test_implement_touching_a_project_is_a_project_job(self):
        for body in ("add an endpoint to app/app", "build x", "app/ and .company/gate.py"):
            p = built("implement: x", body)
            self.assertIn("`.d/bin/cli agent-task", p, body)
            self.assertIn("verify", p, body)
            self.assertIn("AGENTS.md", p, body)
            self.assertNotIn(self.COMPANY, p, body)

    def test_rework_says_which_path(self):
        c = built("rework: 7 (round 2)", "must-fix: .company/team_lead.py:12 wrong")
        self.assertIn(self.COMPANY, c); self.assertNotIn("agent-task", c); self.assertIn("PR 7", c)
        p = built("rework: 7", "must-fix: app/app/main.py:3 wrong")
        self.assertIn("agent-task", p); self.assertNotIn(self.COMPANY, p)

    def test_project_named_without_a_slash_is_a_project_job(self):
        for t, b in (("implement: x", "app: fix .company/README.md link in the app docs"),
                     ("rework: 7", "must-fix: app breaks; CLAUDE.md says so"),
                     ("implement: x", "in `app`, see NOTEBOOK.md")):
            p = built(t, b)
            self.assertIn("agent-task", p, b); self.assertNotIn(self.COMPANY, p, b)

    def test_a_name_that_only_contains_the_project_is_not_the_project(self):
        for b in (".company/x: rename apple", ".company/x: my-app", ".company/x: app.py", ".company/x: webapp"):
            self.assertIn(self.COMPANY, built("implement: x", b), b)

    def test_rules_list_every_gate_file(self):
        p = built("implement: x", "build x")
        for f in ("`.company/gate.py`", "`.company/gate.json`", "`.company/team_lead.py`", "`.company/tools/**`",
                  "`.d/bin/**`", "`.company-map`", "`.github/**`"):
            self.assertIn(f, p, f)

    def test_no_job_reads_the_whole_readme_first(self):
        for t in ("implement: x", "rework: 3", "review: 3", "verify: b", "status: up?", "do something"):
            self.assertNotIn("Read `.company/README.md` first", built(t, "x"), t)

    def test_status_and_other_jobs_read_nothing_up_front(self):
        for t in ("status: up?", "do something"):
            self.assertNotIn("README", built(t, "").split("TASK TITLE")[0], t)

    def test_implement_and_rework_read_the_loop_and_gate_sections(self):
        for t, b in (("implement: x", "build x"), ("rework: 3", "x")):
            head = built(t, b)
            self.assertIn("\"Issue types\"", head); self.assertIn("\"The merge gate\"", head)

    def test_rules_stay_in_every_prompt(self):
        for t in ("implement: x", "rework: 3", "review: 3", "status: up?", "do something"):
            p = built(t, "x")
            for s in ("never change git config", "never push to `main`", "secret", "gate"):
                self.assertIn(s, p.lower() if s != "never push to `main`" else p, (t, s))


class CompanyMapLine(unittest.TestCase):
    def test_company_prompt_names_the_map_rule(self):
        c = team_lead.HOW["company"]
        self.assertIn("docs/architecture.md", c)
        self.assertRegex(c, r"`\.company/team_lead\.py` or `\.company/gate\.py` must update `docs/architecture\.md` in the same branch")


if __name__ == "__main__":
    unittest.main()
