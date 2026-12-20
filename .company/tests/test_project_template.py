"""The project template (.company/templates/project) against real Docker: verify, agent-task, cleanup-hard and the
merge gate on a tiny project, in a temp repo. Skipped, with the reason on stderr, when Docker is unavailable.
Run: python3 -m unittest discover -s .company/tests"""
import os, shutil, subprocess, sys, unittest, uuid
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_init import GIT_ENV, PASSING, FAILING, Repo, env, load, set_test   # noqa: E402

BASE = "python:3.12-slim"       # the template's default BASE_IMAGE


def docker_ok():
    if not shutil.which("docker"): return "docker is not on PATH"
    try: p = subprocess.run(["docker", "info"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e: return "docker info: %s" % e
    return None if p.returncode == 0 else "docker info failed: %s" % (p.stderr or p.stdout).strip()[-200:]


def image_exists(ref):
    return subprocess.run(["docker", "image", "inspect", ref], capture_output=True).returncode == 0


class TemplateWithDocker(unittest.TestCase):
    def setUp(self):
        why = docker_ok()
        if why:
            print("\nskipped TemplateWithDocker: %s" % why, file=sys.stderr)
            self.skipTest(why)
        # in the image store (a BuildKit build alone may not put it there), so "the base image survives" means something
        if not image_exists(BASE):
            p = subprocess.run(["docker", "pull", "-q", BASE], capture_output=True, text=True, timeout=600)
            self.assertEqual(p.returncode, 0, "docker pull %s: %s" % (BASE, p.stderr[-300:]))
        tag = uuid.uuid4().hex[:8]
        self.name, self.task = "tpl" + tag, "t" + tag          # unique: the folder names the Compose project
        self.r = r = Repo(self)                                # under the system temp dir, which Docker can mount
        for args in (["--no-github"], ["--project", self.name]):
            p = r.init(*args); self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        set_test(r, self.name)
        with open(r.path(self.name, ".d", "project.env"), "a") as f:
            f.write("LINT='python3 -m py_compile tests/test_app.py'\n")
        r.commit("install the company")                       # agent-task's worktree checks out the commit
        self.compose = r.path(self.name, ".d", "compose.yaml")
        for proj in (self.name, "%s-%s" % (self.name, self.task), "%s-%s2" % (self.name, self.task)):
            self.addCleanup(self.down, proj)

    def down(self, proj):
        """`-f` is needed: after `run --rm` Compose finds the image only through the file."""
        e = env(COMPOSE_PROJECT_NAME=proj, BASE_IMAGE=BASE, CONTAINER_USER="%d:%d" % (os.getuid(), os.getgid()))
        subprocess.run(["docker", "compose", "-f", self.compose, "-p", proj, "down", "--rmi", "all", "--volumes"],
                       env=e, capture_output=True, timeout=120)
        subprocess.run(["docker", "image", "rm", "-f", "localhost/" + proj], capture_output=True, timeout=60)

    def cli(self, *args, cwd=None):
        p = subprocess.run([".d/bin/cli", *args], cwd=cwd or self.r.path(self.name), env=env(), capture_output=True,
                           text=True, timeout=600)
        out = p.stdout + p.stderr
        if "is empty in the container" in out:
            self.fail("Docker could not bind-mount %s (share that path with Docker):\n%s" % (self.r.root, out))
        return p, out

    def assertOwnedByMe(self, top):
        bad = [os.path.join(d, f) for d, ds, fs in os.walk(top) for f in fs + ds
               if os.lstat(os.path.join(d, f)).st_uid != os.getuid()]
        self.assertEqual(bad, [], "files not owned by the host user")

    def test_verify_agent_task_cleanup_hard_and_gate(self):
        r, name, task = self.r, self.name, self.task
        p, out = self.cli("verify")
        self.assertEqual(p.returncode, 0, out)
        self.assertTrue(p.stdout.rstrip().endswith("verify: PASS"), out)
        self.assertTrue(image_exists("localhost/" + name))
        self.assertTrue(os.path.isdir(r.path(name, ".d", "mnt", "state")))
        self.assertOwnedByMe(r.path(name))
        p, out = self.cli("status")
        self.assertIn("main checkout", out); self.assertIn("image built: yes", out); self.assertIn("Next:", out)

        # agent-task: own worktree and Compose project, caches seeded from the main checkout's .d/mnt/state
        with open(r.path(name, ".d", "mnt", "state", "seed"), "w") as f: f.write("cache\n")
        p, out = self.cli("agent-task", task)
        self.assertEqual(p.returncode, 0, out)
        wt = r.path(name, ".a", task)
        self.assertTrue(os.path.islink(wt))
        self.assertTrue(os.path.isfile(os.path.join(wt, ".d", "mnt", "state", "seed")))
        p, out = self.cli("status", cwd=wt)
        self.assertIn("worktree", out); self.assertIn("%s-%s" % (name, task), out); self.assertIn("image built: no", out)
        p, out = self.cli("verify", cwd=wt)
        self.assertEqual(p.returncode, 0, out)
        self.assertTrue(image_exists("localhost/%s-%s" % (name, task)))

        # a failing test: the last lines of the log, then what to run next
        with open(os.path.join(wt, "tests", "test_broken.py"), "w") as f: f.write(FAILING)
        p, out = self.cli("test", cwd=wt)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("test_broken", out)
        self.assertIn("Next: .d/bin/cli test", out)
        p, out = self.cli("verify", cwd=wt)
        self.assertNotEqual(p.returncode, 0)
        self.assertTrue(p.stdout.rstrip().endswith("verify: FAIL (test)"), out)
        os.remove(os.path.join(wt, "tests", "test_broken.py"))
        self.assertOwnedByMe(os.path.realpath(wt))

        # cleanup-hard in the worktree: its containers, its image and the worktree go; the branch and base image stay
        p, out = self.cli("cleanup-hard", cwd=wt)
        self.assertEqual(p.returncode, 0, out)
        self.assertFalse(os.path.lexists(wt))
        self.assertFalse(image_exists("localhost/%s-%s" % (name, task)))
        self.assertTrue(image_exists(BASE))
        self.assertTrue(image_exists("localhost/" + name))
        self.assertIn(task, r.git("branch", "--list", task))

        # cleanup-hard in the main checkout removes every task's worktree and image too
        p, out = self.cli("agent-task", task + "2"); self.assertEqual(p.returncode, 0, out)
        p, out = self.cli("verify", cwd=r.path(name, ".a", task + "2")); self.assertEqual(p.returncode, 0, out)
        p, out = self.cli("cleanup-hard")
        self.assertEqual(p.returncode, 0, out)
        self.assertFalse(image_exists("localhost/%s-%s2" % (name, task)))
        self.assertFalse(image_exists("localhost/" + name))
        self.assertTrue(image_exists(BASE))
        self.assertEqual(len(r.git("worktree", "list").splitlines()), 1, r.git("worktree", "list"))
        self.assertTrue(os.path.isfile(r.path(name, ".d", "mnt", "state", "seed")))     # state is kept

        # the real gate (the copy's gate.py) on a branch: verify in its own Compose project, then nothing left
        r.git("push", "-q", "origin", "main"); r.git("fetch", "-q", "origin")
        r.git("checkout", "-qb", "feature")
        r.write(name + "/tests/test_more.py", PASSING.replace("class T", "class More"))
        good = r.commit("more tests")
        r.git("checkout", "-q", "main")
        gate = load(r.path(".company", "gate.py"), "company_gate_template")
        task_name = "gate-1-" + good[:8]
        self.addCleanup(self.down, "%s-%s" % (name, task_name))
        with mock.patch.dict(os.environ, GIT_ENV):
            res = gate.run_gate(r.repo, 1, good, limit=900)
        self.assertEqual(res.verdict, gate.PASS, res.text())
        self.assertIn(".d/bin/cli verify -> exit 0", res.text())
        self.assertEqual(res.notes, [], res.text())                    # cleanup-hard worked, no fallback
        self.assertFalse(image_exists("localhost/%s-%s" % (name, task_name)))
        self.assertEqual(len(r.git("worktree", "list").splitlines()), 1, r.git("worktree", "list"))
        self.assertEqual(r.git("status", "--porcelain"), "")


if __name__ == "__main__":
    unittest.main()
