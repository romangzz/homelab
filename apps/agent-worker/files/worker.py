#!/usr/bin/env python3
"""Finzen agent worker: the autonomous development cycle of docs/agent-process.md.

One Plane work item at a time (WIP = 1):

  Ready -> Analyzing -> In Progress -> In Review -> Done
                  \\-> Blocked (budget exceeded / ambiguity), human resolves

For each item: analyze (read-only agent writes a plan), implement (developer
agent; then THIS script runs `task ci` itself, it never trusts the agent's
claim), review (reviewer agent on a different model), deliver (commit, PR into
sprint/<cycle>, wait for GitHub CI, squash-merge). Every step is recorded as a
Plane comment; Blocked items also notify ntfy.

Security model: the pod is the sandbox (non-root, no service-account token,
egress limited by NetworkPolicy). The GitHub and Plane tokens are used only by
this orchestrator, and the coding agents (opencode, `task ci`) run with an
environment that has every credential-looking variable stripped, so nothing
uses them by accident. This is NOT a hard boundary: agent-written code runs in
the same container and could read the mounted token files. The accepted blast
radius is set by the token scopes instead: a fine-grained GitHub token for the
finzen repo only (whose `main` is PR-only with required CI), and a Plane token
for one workspace. Stdlib only, no third-party packages.
"""
import datetime as dt
import html
import json
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path

# ---------------------------------------------------------------- config ---

ENV = os.environ
PLANE_URL = ENV.get("PLANE_URL", "http://plane-api.plane.svc.cluster.local:8000")
WORKSPACE = ENV.get("PLANE_WORKSPACE", "romangzz")
PROJECT_IDENT = ENV.get("PLANE_PROJECT", "FZN")
REPO = ENV.get("GITHUB_REPO", "romangzz/finzen")
WORK = Path(ENV.get("WORK_DIR", "/work"))
REPO_DIR = WORK / "repo"
STATE_FILE = WORK / "worker-state.json"
DEV_MODEL = ENV["DEV_MODEL"]
REVIEW_MODEL = ENV["REVIEW_MODEL"]
NTFY_URL = ENV.get("NTFY_URL", "")
POLL_SECONDS = int(ENV.get("POLL_SECONDS", "120"))
MAX_IMPL_ATTEMPTS = int(ENV.get("MAX_IMPL_ATTEMPTS", "3"))
MAX_REVIEW_ROUNDS = int(ENV.get("MAX_REVIEW_ROUNDS", "3"))
MAX_CI_FIXES = int(ENV.get("MAX_CI_FIXES", "2"))
TASK_BUDGET_SECONDS = int(ENV.get("TASK_BUDGET_SECONDS", str(2 * 3600)))
AGENT_TIMEOUT_SECONDS = int(ENV.get("AGENT_TIMEOUT_SECONDS", str(45 * 60)))
CI_WAIT_SECONDS = int(ENV.get("CI_WAIT_SECONDS", str(30 * 60)))

# Paths the agents must never change: CI, agent instructions, the spec.
PROTECTED = [r"^\.github/", r"^AGENTS\.md$", r"^docs/prd\.md$", r"^docs/architecture\.md$"]

PLANE_KEY = Path(ENV.get("PLANE_TOKEN_FILE", "/secrets/plane/token")).read_text().strip()
GH_TOKEN = Path(ENV.get("GITHUB_TOKEN_FILE", "/secrets/github/token")).read_text().strip()

# Environment for git/gh run by the orchestrator (has the token).
GH_ENV = {**ENV, "GH_TOKEN": GH_TOKEN, "GH_PROMPT_DISABLED": "1"}
# Environment for the coding agents: no credentials at all.
AGENT_ENV = {k: v for k, v in ENV.items()
             if not re.search(r"TOKEN|KEY|SECRET|PASSWORD|GH_|GITHUB", k)}


def log(msg):
    print(f"{dt.datetime.now(dt.timezone.utc):%Y-%m-%dT%H:%M:%SZ} {msg}", flush=True)


class Blocked(Exception):
    """Stop the current item and move it to Blocked with this reason."""


# ------------------------------------------------------------------ plane ---

class Plane:
    def __init__(self):
        self.base = f"{PLANE_URL}/api/v1/workspaces/{WORKSPACE}"
        self.project = next(p for p in self._items(self.get("/projects/"))
                            if p["identifier"] == PROJECT_IDENT)
        self.p = f"/projects/{self.project['id']}"
        self.states = {s["name"]: s["id"] for s in self._items(self.get(f"{self.p}/states/"))}
        self.state_names = {v: k for k, v in self.states.items()}
        missing = {"Ready", "Analyzing", "In Progress", "In Review", "Blocked", "Done"} - set(self.states)
        if missing:
            raise SystemExit(f"Plane project {PROJECT_IDENT} lacks states: {sorted(missing)}")

    @staticmethod
    def _items(d):
        return d.get("results", d) if isinstance(d, dict) else d

    def req(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        for attempt in range(4):
            r = urllib.request.Request(self.base + path, data=data, method=method, headers={
                "X-API-Key": PLANE_KEY, "Content-Type": "application/json", "Accept": "application/json"})
            try:
                with urllib.request.urlopen(r, timeout=30) as resp:
                    raw = resp.read()
                    return json.loads(raw) if raw else None
            except urllib.error.HTTPError as e:
                if e.code == 429 or e.code >= 500:
                    time.sleep(5 * (attempt + 1))
                    continue
                raise RuntimeError(f"Plane {method} {path} -> {e.code}: {e.read()[:300]!r}") from e
            except urllib.error.URLError:
                time.sleep(5 * (attempt + 1))
        raise RuntimeError(f"Plane {method} {path}: retries exhausted")

    def get(self, path):
        return self.req("GET", path)

    def active_cycle(self):
        today = dt.date.today().isoformat()
        for c in self._items(self.get(f"{self.p}/cycles/")):
            start, end = (c.get("start_date") or "")[:10], (c.get("end_date") or "")[:10]
            if start and end and start <= today <= end:
                return c
        return None

    def cycle_items(self, cycle_id):
        refs = self._items(self.get(f"{self.p}/cycles/{cycle_id}/cycle-issues/?per_page=100"))
        out = []
        for ref in refs:
            iid = ref.get("issue") or ref.get("id")
            out.append(self.issue(iid))
        return out

    def issue(self, iid):
        return self.get(f"{self.p}/issues/{iid}/")

    def issue_by_seq(self, seq):
        return self.get(f"/issues/{PROJECT_IDENT}-{seq}/")

    def state_of(self, item):
        s = item.get("state")
        return self.state_names.get(s.get("id") if isinstance(s, dict) else s, "?")

    def set_state(self, item, name):
        self.req("PATCH", f"{self.p}/issues/{item['id']}/", {"state": self.states[name]})
        log(f"{key(item)} -> {name}")

    def comment(self, item, text):
        body = "<p><strong>🤖 agent-worker</strong></p><pre>" + html.escape(text[:60000]) + "</pre>"
        self.req("POST", f"{self.p}/issues/{item['id']}/comments/", {"comment_html": body})

    def human_comments(self, item):
        cs = self._items(self.get(f"{self.p}/issues/{item['id']}/comments/"))
        texts = []
        for c in cs:
            h = c.get("comment_html") or ""
            if "agent-worker" in h:
                continue
            texts.append(re.sub(r"<[^>]+>", " ", html.unescape(h)).strip())
        return [t for t in texts if t]


def key(item):
    return f"{PROJECT_IDENT}-{item.get('sequence_id')}"


def description(item):
    h = item.get("description_html") or ""
    h = re.sub(r"<br\s*/?>|</p>|</li>|</h\d>", "\n", h)
    return html.unescape(re.sub(r"<[^>]+>", "", h)).strip() or (item.get("description_stripped") or "")


def deps(item):
    """FZN-n references on the item's 'Depends on:' line (the planner's template)."""
    m = re.search(r"Depends on:(.*)", description(item), re.I)
    if not m:
        return []
    return [int(n) for n in re.findall(rf"{PROJECT_IDENT}-(\d+)", m.group(1))]


# -------------------------------------------------------------- processes ---

def run(cmd, cwd=None, env=None, timeout=900, check=True):
    p = subprocess.run(cmd, cwd=cwd, env=env or GH_ENV, capture_output=True, text=True, timeout=timeout)
    if check and p.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd[:3])}... exit {p.returncode}: {(p.stderr or p.stdout)[-1500:]}")
    return p


def git(*args, check=True):
    return run(["git", *args], cwd=REPO_DIR, check=check)


def tail(s, n=6000):
    return s if len(s) <= n else "…(truncated)…\n" + s[-n:]


ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _opencode(args, timeout):
    try:
        p = subprocess.run(["opencode", "run", *args], cwd=REPO_DIR, env=AGENT_ENV,
                           capture_output=True, text=True, timeout=timeout)
        out = p.stdout + ("\n" + p.stderr if p.returncode else "")
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or "") if isinstance(e.stdout, str) else ""
        out += f"\n[agent timed out after {timeout}s]"
    return ANSI.sub("", out)


def agent(name, model, prompt, timeout=AGENT_TIMEOUT_SECONDS, final_marker=None):
    """Run an opencode agent non-interactively in the repo, credential-free env.

    Reasoning models can spend their whole output budget thinking and end
    without an answer (finish=length). If `final_marker` (e.g. "STATUS:") is
    missing from the output, resume the same session once and ask for the
    final answer only, instead of failing the item.
    """
    log(f"agent {name} ({model}) starting")
    t0 = time.time()
    base = ["--agent", name, "-m", model, "--dir", str(REPO_DIR)]
    out = _opencode([*base, prompt], timeout)
    if final_marker and final_marker not in out:
        log(f"agent {name}: no '{final_marker}' line; resuming the session for the final answer")
        out += "\n" + _opencode([*base, "--continue",
                                 f"Stop investigating. Write your final answer now, in the required format, "
                                 f"ending with the '{final_marker}' line."], timeout)
    log(f"agent {name} done in {int(time.time() - t0)}s")
    return out


def task_ci():
    """The authoritative check: same as GitHub CI's `go` job."""
    p = subprocess.run(["task", "ci"], cwd=REPO_DIR, env=AGENT_ENV, capture_output=True, text=True, timeout=1800)
    return p.returncode == 0, tail(p.stdout + "\n" + p.stderr, 8000)


def notify(title, msg, priority="default"):
    if not NTFY_URL:
        return
    try:
        req = urllib.request.Request(NTFY_URL, data=msg.encode(), method="POST",
                                     headers={"Title": title, "Priority": priority, "Tags": "robot"})
        urllib.request.urlopen(req, timeout=10).read()
    except Exception as e:  # notifications must never break the loop
        log(f"ntfy failed: {e}")


# -------------------------------------------------------------------- git ---

def ensure_repo():
    if not (REPO_DIR / ".git").exists():
        REPO_DIR.parent.mkdir(parents=True, exist_ok=True)
        run(["git", "clone", f"https://github.com/{REPO}.git", str(REPO_DIR)])
    git("config", "user.name", "Finzen Agent")
    git("config", "user.email", "finzen-agent@users.noreply.github.com")
    git("fetch", "--prune", "origin")


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:40] or "sprint"


def ensure_sprint_branch(cycle):
    br = f"sprint/{slug(cycle['name'])}"
    if git("ls-remote", "--exit-code", "--heads", "origin", br, check=False).returncode != 0:
        git("push", "origin", f"origin/main:refs/heads/{br}")
        log(f"created {br} from main")
    git("fetch", "origin", br)
    return br


def start_task_branch(sprint, item):
    br = f"task/{key(item)}"
    git("reset", "--hard")
    git("clean", "-fdx", "-e", ".task")
    git("checkout", "-B", br, f"origin/{sprint}")
    return br


def changed_files(sprint):
    git("add", "-A")
    out = git("diff", "--cached", "--name-only", f"origin/{sprint}").stdout.split()
    return out


def check_protected(files):
    bad = [f for f in files if any(re.search(p, f) for p in PROTECTED)]
    if bad:
        raise Blocked(f"The change touches protected paths {bad}. Agents may not modify CI, "
                      "AGENTS.md or the spec; adjust the work item or make that change yourself.")


# ------------------------------------------------------------------ steps ---

def item_brief(item, plane):
    feedback = plane.human_comments(item)
    fb = "\n\nHuman comments on this item (newest last):\n" + "\n---\n".join(feedback) if feedback else ""
    return f"Work item {key(item)}: {item['name']}\n\n{description(item)}{fb}"


def analyze(item, plane):
    out = agent("analyst", REVIEW_MODEL, item_brief(item, plane), final_marker="STATUS:")
    m = re.search(r"STATUS:\s*BLOCKED:?\s*(.+)", out)
    if m:
        raise Blocked("Analysis found the item not implementable as written:\n" + m.group(1).strip())
    if "STATUS: OK" not in out:
        raise Blocked("The analyst produced no usable plan (no 'STATUS: OK').\n\n" + tail(out, 3000))
    plan = out.split("STATUS: OK")[0].strip()
    plane.comment(item, "Plan:\n\n" + tail(plan, 12000))
    return plan


def implement(item, plane, plan, sprint, deadline, extra=""):
    feedback = extra
    for attempt in range(1, MAX_IMPL_ATTEMPTS + 1):
        if time.time() > deadline:
            raise Blocked("Time budget for this item exceeded during implementation.")
        prompt = (f"{item_brief(item, plane)}\n\nApproved plan:\n{plan}\n"
                  + (f"\nThe previous attempt failed. Fix this:\n{feedback}\n" if feedback else ""))
        agent("developer", DEV_MODEL, prompt)
        files = changed_files(sprint)
        if not files:
            feedback = "No files were changed. Implement the item."
            plane.comment(item, f"Attempt {attempt}: the developer agent changed nothing.")
            continue
        check_protected(files)
        ok, out = task_ci()
        if ok:
            plane.comment(item, f"Attempt {attempt}: `task ci` green. Files changed:\n" + "\n".join(files))
            return files
        feedback = "`task ci` failed:\n" + out
        plane.comment(item, f"Attempt {attempt}: `task ci` failed.\n\n" + tail(out, 4000))
    raise Blocked(f"`task ci` still failing after {MAX_IMPL_ATTEMPTS} attempts.\n\n" + tail(feedback, 4000))


def review(item, plane, plan, sprint, deadline):
    for rnd in range(1, MAX_REVIEW_ROUNDS + 1):
        diff = git("diff", "--cached", f"origin/{sprint}").stdout
        (WORK / "review.diff").write_text(diff)
        prompt = (f"{item_brief(item, plane)}\n\nApproved plan:\n{plan}\n\n"
                  f"The full diff to review is in {WORK / 'review.diff'} ({len(diff)} bytes). Read it.")
        out = agent("reviewer", REVIEW_MODEL, prompt, final_marker="VERDICT:")
        if re.search(r"VERDICT:\s*APPROVE", out):
            plane.comment(item, f"Review round {rnd}: approved.\n\n" + tail(out, 4000))
            return
        findings = out.split("VERDICT")[0] if "VERDICT" in out else out
        plane.comment(item, f"Review round {rnd}: changes requested.\n\n" + tail(findings, 6000))
        if rnd == MAX_REVIEW_ROUNDS:
            break
        implement(item, plane, plan, sprint, deadline, extra="Reviewer findings to address:\n" + findings)
    raise Blocked(f"Reviewer still requests changes after {MAX_REVIEW_ROUNDS} rounds; see the comments above.")


def wait_checks(pr):
    deadline = time.time() + CI_WAIT_SECONDS
    time.sleep(20)  # let GitHub register the checks
    while time.time() < deadline:
        p = run(["gh", "pr", "checks", str(pr), "-R", REPO, "--json", "name,bucket"], check=False)
        try:
            checks = json.loads(p.stdout or "[]")
        except json.JSONDecodeError:
            checks = []
        if checks and all(c["bucket"] in ("pass", "skipping") for c in checks):
            return True, ""
        if any(c["bucket"] in ("fail", "cancel") for c in checks):
            head = run(["gh", "pr", "view", str(pr), "-R", REPO, "--json", "headRefName", "-q", ".headRefName"]).stdout.strip()
            run_id = run(["gh", "run", "list", "-R", REPO, "--branch", head, "--limit", "1",
                          "--json", "databaseId", "-q", ".[0].databaseId"], check=False).stdout.strip()
            logs = run(["gh", "run", "view", run_id, "-R", REPO, "--log-failed"], check=False) if run_id else None
            failed = [c["name"] for c in checks if c["bucket"] in ("fail", "cancel")]
            return False, f"Failed checks: {failed}\n" + (tail(logs.stdout or logs.stderr, 6000) if logs else "")
        time.sleep(20)
    return False, f"CI did not finish within {CI_WAIT_SECONDS}s."


def deliver(item, plane, plan, sprint, branch, files, deadline):
    title = f"{key(item)}: {item['name']}"
    git("commit", "-m", title, "-m", f"Plane: {key(item)}\nImplemented by the Finzen agent worker.")
    git("push", "--force-with-lease", "-u", "origin", branch)
    body = (f"Implements **{key(item)}**: {item['name']}\n\n### Plan\n{plan[:6000]}\n\n"
            f"### Files\n" + "\n".join(f"- `{f}`" for f in files) +
            "\n\nLocal `task ci`: green. Review: approved by the reviewer agent.\n\n🤖 Finzen agent worker")
    existing = run(["gh", "pr", "list", "-R", REPO, "--head", branch, "--json", "number", "-q", ".[0].number"]).stdout.strip()
    pr = existing or run(["gh", "pr", "create", "-R", REPO, "--base", sprint, "--head", branch,
                          "--title", title, "--body", body]).stdout.strip().rsplit("/", 1)[-1]
    plane.comment(item, f"PR opened: https://github.com/{REPO}/pull/{pr}")
    for fix in range(MAX_CI_FIXES + 1):
        ok, out = wait_checks(pr)
        if ok:
            run(["gh", "pr", "merge", str(pr), "-R", REPO, "--squash", "--delete-branch"])
            plane.comment(item, f"CI green; squash-merged into {sprint}: https://github.com/{REPO}/pull/{pr}")
            return pr
        if fix == MAX_CI_FIXES or time.time() > deadline:
            break
        plane.comment(item, f"GitHub CI failed on the PR (fix {fix + 1}/{MAX_CI_FIXES}).\n\n" + tail(out, 4000))
        implement(item, plane, plan, sprint, deadline, extra="GitHub CI failed on the PR:\n" + out)
        git("commit", "-m", f"{key(item)}: fix CI")
        git("push", "origin", branch)
    raise Blocked(f"GitHub CI still failing on PR #{pr}.\n\n" + tail(out, 4000))


def process(item, plane, sprint):
    deadline = time.time() + TASK_BUDGET_SECONDS
    branch = None
    try:
        plane.set_state(item, "Analyzing")
        plane.comment(item, f"Picked up. Budget: {TASK_BUDGET_SECONDS // 60} min, models: dev={DEV_MODEL}, review={REVIEW_MODEL}.")
        branch = start_task_branch(sprint, item)
        plan = analyze(item, plane)
        plane.set_state(item, "In Progress")
        files = implement(item, plane, plan, sprint, deadline)
        plane.set_state(item, "In Review")
        review(item, plane, plan, sprint, deadline)
        pr = deliver(item, plane, plan, sprint, branch, changed_files(sprint), deadline)
        plane.set_state(item, "Done")
        notify(f"{key(item)} done", f"{item['name']}\nhttps://github.com/{REPO}/pull/{pr}", "low")
    except Blocked as b:
        block(item, plane, str(b), branch)
    except Exception as e:
        block(item, plane, f"Unexpected worker error: {e}\n\n{traceback.format_exc()[-3000:]}", branch)


def block(item, plane, reason, branch):
    log(f"{key(item)} BLOCKED: {reason.splitlines()[0]}")
    wip = ""
    try:
        if branch and git("status", "--porcelain").stdout.strip():
            git("add", "-A")
            git("commit", "-m", f"{key(item)}: work in progress (blocked)", check=False)
            git("push", "--force-with-lease", "-u", "origin", branch, check=False)
            wip = f"\n\nWork in progress pushed to branch {branch}."
    except Exception as e:
        wip = f"\n\n(Could not push work in progress: {e})"
    try:
        plane.comment(item, "BLOCKED\n\n" + reason + wip +
                      "\n\nTo retry: answer in a comment (the next attempt reads it) and move the item back to Ready.")
        plane.set_state(item, "Blocked")
    finally:
        notify(f"{key(item)} blocked", f"{item['name']}\n{reason.splitlines()[0][:300]}", "high")


# ------------------------------------------------------------------- loop ---

def load_state():
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:
        return {}


def save_state(s):
    STATE_FILE.write_text(json.dumps(s))


def recover(plane, items):
    """Items left mid-flight by a restart go back to Ready."""
    for it in items:
        if plane.state_of(it) in ("Analyzing", "In Progress", "In Review"):
            plane.comment(it, "The worker restarted while this item was in progress; moving it back to Ready to retry.")
            plane.set_state(it, "Ready")


def next_item(plane, items):
    by_seq = {it["sequence_id"]: it for it in items}
    for it in sorted(items, key=lambda i: (i.get("sort_order") or 0, i["sequence_id"])):
        if plane.state_of(it) != "Ready":
            continue
        pending = []
        for d in deps(it):
            dep = by_seq.get(d) or plane.issue_by_seq(d)
            if plane.state_of(dep) != "Done":
                pending.append(f"{PROJECT_IDENT}-{d}")
        if not pending:
            return it
        log(f"{key(it)} waits on {pending}")
    return None


def main():
    log(f"starting: repo={REPO} project={PROJECT_IDENT} dev={DEV_MODEL} review={REVIEW_MODEL}")
    plane = Plane()
    log(f"Plane OK: project {plane.project['name']}, states {sorted(plane.states)}")
    ensure_repo()
    state = load_state()
    recovered = False
    while True:
        try:
            cycle = plane.active_cycle()
            if not cycle:
                log("no active cycle (none whose dates include today); idle")
                time.sleep(POLL_SECONDS)
                continue
            items = plane.cycle_items(cycle["id"])
            if not recovered:
                recover(plane, items)
                items = plane.cycle_items(cycle["id"])
                recovered = True
            git("fetch", "--prune", "origin")
            sprint = ensure_sprint_branch(cycle)
            item = next_item(plane, items)
            if item:
                state.pop("finished_cycle", None)
                save_state(state)
                process(item, plane, sprint)
                continue
            open_states = {"Ready", "Analyzing", "In Progress", "In Review"}
            if not any(plane.state_of(i) in open_states for i in items) and state.get("finished_cycle") != cycle["id"]:
                done = sum(plane.state_of(i) == "Done" for i in items)
                blocked = [key(i) for i in items if plane.state_of(i) == "Blocked"]
                notify(f"Cycle '{cycle['name']}' finished",
                       f"{done} done, {len(blocked)} blocked {blocked}\nReview the sprint PR: {sprint} -> main", "high")
                state["finished_cycle"] = cycle["id"]
                save_state(state)
            time.sleep(POLL_SECONDS)
        except Exception as e:
            log(f"loop error: {e}\n{traceback.format_exc()[-2000:]}")
            time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    if "--check" in sys.argv:
        pl = Plane()
        print("Plane OK:", pl.project["name"], sorted(pl.states))
        print("active cycle:", (pl.active_cycle() or {}).get("name"))
        sys.exit(0)
    main()
