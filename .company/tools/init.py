#!/usr/bin/env python3
"""Plug the company into a repo: copy `.company/` to the repo root, then run

  python3 .company/tools/init.py [--founder NAME] [--repo OWNER/NAME] [--no-github]   set up the repo (idempotent)
  python3 .company/tools/init.py --project DIR                                       add a project from the template
  python3 .company/tools/init.py --check [--repo OWNER/NAME]                         check the setup; exit 1 if broken

It always works on the repo that holds this `.company/` (wherever it is started from) and never overwrites a file.
GitHub setup (labels, the CTO log and lessons inbox issues) needs GH_TOKEN; it is skipped without it. Stdlib only.
"""
import argparse, json, os, re, shutil, stat, subprocess, sys, time, urllib.error, urllib.parse, urllib.request

COMPANY_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(COMPANY_DIR)                       # the repo root: .company/ lives there
TEMPLATES = os.path.join(COMPANY_DIR, "templates")
GITIGNORE = ("__pycache__/", ".a/")
LABELS = {  # name -> (color, description)
    "needs-review": ("fbca04", "loop: a review runs next"),
    "needs-rework": ("d93f0b", "loop: a rework runs next"),
    "needs-security": ("b60205", "loop: the security step runs next"),
    "round-1": ("c5def5", "loop round"), "round-2": ("bfd4f2", "loop round"), "round-3": ("a2c4ef", "loop round"),
    "for-human": ("0e8a16", "for the Founder or CTO; the Team Lead skips it"),
    "cto-log": ("5319e7", "the CTO log: goal, scoreboard, rules, queue"),
    "lessons": ("1d76db", "lessons inbox, emptied into NOTEBOOK.md at session end"),
}
ISSUES = {  # label -> (title, body); each is also labelled for-human so the Team Lead skips it
    "cto-log": ("CTO log", "CTO log. Read first in any new session, then `NOTEBOOK.md` and the `lessons` inbox. Not a job "
                "(`for-human`, so the Team Lead skips it). The CTO keeps this body current and adds one short comment per step.\n\n"
                "## Goal\n(the Founder's goal)\n\n## Scoreboard\n| Measure | Now |\n|---|---|\n| Reliability: runs ending with a real verdict | 0 of 0 |\n\n"
                "## Queue\n1. (first job)\n\n## Rules\n- Red lines (wait for the Founder): data deletion, money, secrets/permissions, "
                "public interfaces, new deps, gate files, changes to these rules."),
    "lessons": ("Lessons inbox", "Inbox for lessons from working with the Founder. When the Founder corrects the CTO, add a "
                "comment here at once: what happened + a one-line rule. At session end the CTO moves them into `NOTEBOOK.md`, "
                "merging duplicates, then empties this inbox. Not a job (`for-human`)."),
}
LIST_LAG = 5     # seconds: GitHub's issue list can lag just-created issues; --check looks once more after this
CONTRACT = ("agent-task", "verify", "cleanup-hard")   # what the Team Lead and the gate call on a project's cli
# A project's folder name names its Compose project (the gate uses only the folder name): the cli's agent-task rule.
NAME = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
DOCKER_FILES = ("compose.yaml", "compose.yml", "docker-compose.yml", "docker-compose.yaml", "Dockerfile")  # as gate.py


def git(*a):
    r = subprocess.run(["git", *a], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def repo_from_url(url):
    m = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?/?$", url or "")
    return m.group(1) if m else None


def github_repo(args):
    """Same rule as the Team Lead: MAILBOX_REPO, else the GitHub repo of `origin` (--repo wins over both)."""
    return args.repo or os.environ.get("MAILBOX_REPO") or repo_from_url(git("remote", "get-url", "origin"))


def say(status, what): print("%-8s %s" % (status, what))


def write(path, text):
    """Create `path` with `text` unless it exists. Returns True if written."""
    if os.path.lexists(path): say("kept", path); return False
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w") as f: f.write(text)
    say("created", path); return True


def template(rel):
    with open(os.path.join(TEMPLATES, rel)) as f: return f.read()


def projects(root="."):
    """Folders (relative, '' for the root) with `.d/bin/cli`, outside .git, .a/ worktrees and .company/ (templates)."""
    out = []
    for d, dirs, files in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x not in (".git", ".a", "node_modules", ".company"))
        if os.path.basename(d) == "bin" and "cli" in files and os.path.basename(os.path.dirname(d)) == ".d":
            rel = os.path.relpath(os.path.dirname(os.path.dirname(d)), root)
            out.append("" if rel == "." else rel)
    return sorted(out)


# --- GitHub ---------------------------------------------------------------------------------------------------------
def api(path, method="GET", body=None, token=None):
    req = urllib.request.Request("https://api.github.com" + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json",
                                          "Content-Type": "application/json", "User-Agent": "company-init"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = r.read()
            return r.status, json.loads(data) if data else None
    except urllib.error.HTTPError as e:
        return e.code, None
    except (urllib.error.URLError, OSError) as e:
        return "error: %s" % e, None


def github_setup(repo, token, check_only=False):
    """Create the company's labels and its two standing issues where missing (check_only: only report). True if all
    are there (or were created)."""
    st, labels = api("/repos/%s/labels?per_page=100" % repo, token=token)
    if st != 200:
        say("FAIL", "GH_TOKEN can't read %s (HTTP %s)" % (repo, st)); return False
    ok, have = True, {l["name"] for l in labels or []}
    for name, (color, desc) in LABELS.items():
        if name in have: continue
        if check_only: say("MISSING", "label %s" % name); ok = False; continue
        st, _ = api("/repos/%s/labels" % repo, "POST", {"name": name, "color": color, "description": desc}, token)
        say("created" if st == 201 else "FAIL", "label %s" % name); ok &= st == 201
    for lab, (title, body) in ISSUES.items():
        q = "/repos/%s/issues?state=open&labels=%s&per_page=1" % (repo, urllib.parse.quote(lab))
        st, found = api(q, token=token)
        if st == 200 and not found and check_only:          # e.g. --check right after init.py created it
            time.sleep(LIST_LAG); st, found = api(q, token=token)
        if st != 200:
            say("FAIL", "can't list issues labelled %s (HTTP %s)" % (lab, st)); ok = False; continue
        if found: say("ok", "open issue labelled %s: #%d" % (lab, found[0]["number"])); continue
        if check_only: say("MISSING", "open issue labelled %s" % lab); ok = False; continue
        st, new = api("/repos/%s/issues" % repo, "POST", {"title": title, "body": body, "labels": [lab, "for-human"]}, token)
        say("created" if st == 201 else "FAIL", "issue %s%s" % (title, " #%d" % new["number"] if st == 201 else ""))
        ok &= st == 201
    return ok


# --- commands -------------------------------------------------------------------------------------------------------
def setup(args):
    repo = github_repo(args)
    founder = "the Founder (%s)" % args.founder if args.founder else "the Founder"
    listed = "".join("- `%s/`: read its `AGENTS.md` and use `.d/bin/cli`.\n" % (p or ".") for p in projects())
    write("CLAUDE.md", template("repo/CLAUDE.md").format(founder=founder, repo=repo or "<owner>/<repo>",
                                                         projects=listed or "(none yet)\n"))
    write("NOTEBOOK.md", template("repo/NOTEBOOK.md"))
    write(os.path.join("docs", "architecture.md"), template("repo/docs/architecture.md"))
    gi = open(".gitignore").read() if os.path.exists(".gitignore") else ""
    add = [l for l in GITIGNORE if l not in gi.splitlines()]
    if add:
        with open(".gitignore", "a") as f: f.write(("" if not gi or gi.endswith("\n") else "\n") + "\n".join(add) + "\n")
        say("updated", ".gitignore (+%s)" % " ".join(add))
    token = os.environ.get("GH_TOKEN")
    if args.no_github: say("skipped", "GitHub setup (--no-github)")
    elif not repo: say("skipped", "GitHub setup: no GitHub `origin` remote; pass --repo OWNER/NAME or set MAILBOX_REPO")
    elif not token: say("skipped", "GitHub setup: GH_TOKEN not set (labels and issues; run again with it)")
    elif not github_setup(repo, token): return 1
    print("next: add a project (--project <folder>), commit, then: python3 .company/tools/init.py --check")
    return 0


def add_project(d, cwd):
    d = os.path.relpath(os.path.realpath(os.path.join(cwd, d)), os.path.realpath(ROOT))
    if d == ".." or d.startswith(".." + os.sep) or d.split(os.sep)[0] in (".git", ".company", ".a"):
        print("refused: the project folder must be inside the repo (not .git, .company or .a): %s" % d, file=sys.stderr)
        return 2
    if d == ".":
        print("refused: a project needs its own folder, not the repo root", file=sys.stderr); return 2
    name = os.path.basename(d)
    if not NAME.match(name):
        print("refused: the folder name names the project's Docker project, so it must match %s: %s"
              % (NAME.pattern, name), file=sys.stderr); return 2
    if os.path.lexists(os.path.join(d, ".d", "bin", "cli")):
        print("refused: %s is already a project (it has .d/bin/cli); nothing copied" % d, file=sys.stderr); return 2
    same = [p for p in projects() if p != d and os.path.basename(p) == name]
    if same:
        print("refused: another project already uses the folder name %s (%s); the gate names Docker projects by "
              "folder name only" % (name, ", ".join(same)), file=sys.stderr); return 2
    src = os.path.join(TEMPLATES, "project")
    for base, _, files in os.walk(src):
        for f in sorted(files):
            rel = os.path.relpath(os.path.join(base, f), src)
            dst = os.path.join(d, rel)
            if os.path.lexists(dst): say("kept", dst); continue
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(os.path.join(base, f), dst)
            say("created", dst)
    cli = os.path.join(d, ".d", "bin", "cli")
    os.chmod(cli, os.stat(cli).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    print("next: set TEST (and LINT, BASE_IMAGE) in %s and the toolchain in %s, run .d/bin/cli verify from %s, list "
          "the project in CLAUDE.md and docs/architecture.md (the project's first `implement:` issue can do these steps)"
          % (os.path.join(d, ".d", "project.env"), os.path.join(d, ".d", "Dockerfile"), d))
    return 0


def check(args):
    ok = True
    def need(cond, what, fix=""):
        nonlocal ok
        say("ok" if cond else "FAIL", what + ("" if cond else ("  -> " + fix if fix else "")))
        ok &= bool(cond)
    def want(cond, what, fix=""):
        say("ok" if cond else "warn", what + ("" if cond else ("  -> " + fix if fix else "")))
    top = git("rev-parse", "--show-toplevel")
    need(top and os.path.realpath(top) == os.path.realpath("."), "a git repo with .company/ at its root",
         "move .company/ to the repo root")
    need(sys.version_info >= (3, 9), "python3 >= 3.9 (%d.%d)" % sys.version_info[:2])
    repo = github_repo(args)
    need(repo, "GitHub repo: %s" % repo, "add a GitHub `origin` remote or set MAILBOX_REPO")
    for f in ("CLAUDE.md", "NOTEBOOK.md", "docs/architecture.md"):
        need(os.path.isfile(f), f, "python3 .company/tools/init.py")
    claude = open("CLAUDE.md", errors="replace").read() if os.path.isfile("CLAUDE.md") else ""
    if claude: need(".company/README.md" in claude, "CLAUDE.md points agents to .company/README.md")
    want(shutil.which("claude"), "`claude` CLI on PATH (the Team Lead's machine needs it)")
    want(shutil.which("docker"), "docker on PATH (needed only by projects with .d/compose.yaml or .d/Dockerfile)")
    ps = projects()
    want(ps, "projects: %s" % (", ".join(p or "." for p in ps) or "none"), "python3 .company/tools/init.py --project <folder>")
    dockers = [p or "." for p in ps if any(os.path.isfile(os.path.join(p, ".d", f)) for f in DOCKER_FILES)]
    if dockers:
        try: rc = subprocess.run(["docker", "info"], capture_output=True, timeout=60).returncode
        except (OSError, subprocess.TimeoutExpired): rc = None
        need(rc == 0, "docker info (Docker projects: %s)" % ", ".join(dockers), "install or start Docker")
    for p in ps:
        cli = os.path.join(p, ".d", "bin", "cli")
        need(os.access(cli, os.X_OK), "%s is executable" % cli, "chmod +x " + cli)
        text = open(cli, errors="replace").read()
        miss = [c for c in CONTRACT if not re.search(r"(^|\n)\s*(function\s+)?%s\s*\(\)" % re.escape(c), text)
                and not re.search(r"(^|[\s|(])%s\)" % re.escape(c), text)]
        need(not miss, "%s has %s" % (cli, ", ".join(CONTRACT)), "missing: " + ", ".join(miss))
        need(os.path.isfile(os.path.join(p, "AGENTS.md")), "%s/AGENTS.md" % (p or "."))
        want(os.path.isfile(os.path.join(p, ".company-map")), "%s/.company-map" % (p or "."), "structural paths for map-check")
        want(("`%s/`" % p) in claude if p else True, "CLAUDE.md lists %s/" % p, "add a line under Projects")
    token = os.environ.get("GH_TOKEN")
    if repo and token: ok &= github_setup(repo, token, check_only=True)
    else: say("skipped", "GitHub checks (set GH_TOKEN)")
    print("check: %s" % ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--founder", help="the Founder's name for CLAUDE.md (default: just 'the Founder')")
    ap.add_argument("--repo", metavar="OWNER/NAME", help="the GitHub repo (default: MAILBOX_REPO, else origin)")
    ap.add_argument("--no-github", action="store_true", help="skip labels and issues")
    ap.add_argument("--project", metavar="DIR", help="add a project from the template")
    ap.add_argument("--check", action="store_true", help="check the setup; exit 1 if broken")
    a = ap.parse_args(argv)
    cwd = os.getcwd()
    os.chdir(ROOT)
    if a.check: return check(a)
    if a.project: return add_project(a.project, cwd)
    return setup(a)


if __name__ == "__main__":
    sys.exit(main())
