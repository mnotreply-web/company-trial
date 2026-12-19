"""map-check: a structural change must update docs/architecture.md in the same branch. Structural paths come from
the company's own pattern plus each project's `.factory-map`.
Run: python3 -m unittest discover -s .factory/tests"""
import os, shutil, subprocess, tempfile, unittest

SCRIPT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "tools", "map-check.sh"))
PROJECT_MAP = "# comment\n\n^\\.d/(compose\\.yaml|Dockerfile)$\n^py/migrations/versions/\nadded:^py/src/app/[^/]+\\.py$\n"


class MapCheck(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.root, True)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@t"); self.git("config", "user.name", "t")
        self.write("proj/.factory-map", PROJECT_MAP)
        self.write("proj/py/src/app/http.py", "x")
        self.write(".factory/team_lead.py", "x")
        self.write("docs/architecture.md", "map")
        self.git("add", "-A"); self.git("commit", "-qm", "base"); self.git("branch", "base")
        self.git("checkout", "-qb", "work")

    def git(self, *a):
        return subprocess.run(["git"] + list(a), cwd=self.root, capture_output=True, text=True, check=True).stdout

    def write(self, rel, text):
        path = os.path.join(self.root, rel); os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f: f.write(text)

    def change(self, *files, cwd=None):
        for f in files: self.write(f, "changed " + f)
        self.git("add", "-A"); self.git("commit", "-qm", "work")
        return subprocess.run(["bash", SCRIPT, "base"], cwd=cwd or self.root, capture_output=True, text=True)

    def assertStructural(self, p, path):
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("STRUCTURAL CHANGE WITHOUT MAP UPDATE", p.stdout)
        self.assertIn(path, p.stdout)

    def test_maps_inside_the_factory_are_templates_not_projects(self):
        self.write(".factory/templates/project/.factory-map", "^\\.d/\n")
        self.git("add", "-A"); self.git("commit", "-qm", "template"); self.git("branch", "-f", "base")
        p = self.change(".factory/templates/project/.d/bin/cli")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("map: unchanged", p.stdout)

    def test_plain_change_is_not_structural(self):
        p = self.change("proj/py/src/app/http.py", "README.md")
        self.assertEqual((p.returncode, p.stdout.strip()), (0, "map: unchanged (no structural change)"))

    def test_company_pattern(self):
        self.assertStructural(self.change(".factory/team_lead.py"), ".factory/team_lead.py")

    def test_gate_is_company_code_too(self):
        self.assertStructural(self.change(".factory/gate.py"), ".factory/gate.py")

    def test_project_patterns_any_change(self):
        self.assertStructural(self.change("proj/.d/Dockerfile"), "proj/.d/Dockerfile")
        self.assertStructural(self.change("proj/py/migrations/versions/0003_x.py"), "proj/py/migrations/versions/0003_x.py")

    def test_added_prefix_counts_only_new_or_removed_files(self):
        self.assertStructural(self.change("proj/py/src/app/new.py"), "proj/py/src/app/new.py")

    def test_moved_structural_file_counts_under_its_old_path(self):
        # without --no-renames a move shows only its new path: a structural file moved out was missed
        self.write("proj/.d/compose.yaml", "services: {}\n" * 20)
        self.git("add", "-A"); self.git("commit", "-qm", "compose"); self.git("branch", "-f", "base")
        for old, new in (("proj/.d/compose.yaml", "proj/compose.yaml"), ("proj/py/src/app/http.py", "proj/py/http.py"),
                         (".factory/team_lead.py", ".factory/lead.py")):
            with self.subTest(old):
                self.git("checkout", "-q", "-B", "work", "base")
                self.git("mv", old, new); self.git("commit", "-qm", "move")
                self.assertStructural(subprocess.run(["bash", SCRIPT, "base"], cwd=self.root, capture_output=True,
                                                     text=True), old)

    def test_patterns_are_relative_to_their_project(self):
        p = self.change(".d/Dockerfile", "other/.d/Dockerfile")     # not inside proj/
        self.assertEqual(p.returncode, 0, p.stdout)

    def test_root_level_factory_map(self):
        self.write(".factory-map", "^infra/\n")
        self.assertStructural(self.change("infra/main.tf"), "infra/main.tf")

    def test_map_updated_passes(self):
        p = self.change(".factory/team_lead.py", "docs/architecture.md")
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertIn("map: changed and updated", p.stdout)

    def test_runs_from_any_folder(self):
        self.assertStructural(self.change(".factory/team_lead.py", cwd=os.path.join(self.root, ".factory")),
                              ".factory/team_lead.py")


if __name__ == "__main__":
    unittest.main()
