"""The seven concepts travel with the company folder; the token wording in the skip-line rule.
Run: python3 -m unittest discover -s .company/tests"""
import os, re, unittest

README = os.path.join(os.path.dirname(__file__), "..", "README.md")
TITLES = ("A project carries its whole environment", "One interface: the project CLI",
          "The project tells you what to do next", "Containers are disposable, state isn't",
          "Parallel work in isolated worktrees", "Done means proven, the way a person would prove it",
          "Simple, and built to be built on")


def text():
    with open(README) as f: return f.read()


class Concepts(unittest.TestCase):
    def section(self):
        t = text()
        start = t.index("\n## Project contract\n")
        return t[start:t.index("\n## ", start + 1)]

    def test_seven_concepts_under_the_project_contract(self):
        s = self.section()
        for n, title in enumerate(TITLES, 1):
            self.assertIn("### %d. %s\n" % (n, title), s)
        self.assertEqual(len(re.findall(r"^\*Why:\* ", s, re.M)), 7)


class TokenWording(unittest.TestCase):
    def test_skip_line_says_engineers_inherit_the_environment(self):
        line = next(l for l in text().splitlines() if "**Skip line**" in l)
        self.assertNotIn("Engineers run with `GH_TOKEN`", line)
        self.assertIn("Engineers inherit the Team Lead's environment, so give it only a scoped or sandboxed token, "
                      "so nothing an Engineer can write on GitHub", line)


class RootReadmeLinks(unittest.TestCase):
    def test_root_readme_links_instead_of_copying(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "..", "README.md")) as f: t = f.read()
        self.assertNotIn("*Why:*", t)
        self.assertIn("`.company/README.md`", t)
        for n, title in enumerate(TITLES, 1): self.assertNotIn("### %d. %s" % (n, title), t)
