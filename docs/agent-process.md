# Autonomous agent development process

How a software project goes from specification to delivered code with local
agents running unattended on the homelab. Humans own **specification,
refinement and sprint review**; agents own the **development cycle**
(understand → implement → review → deliver) one task at a time.

> Status (2026-11-08): **Plane running; agent-worker deployed** for the first
> project, Finzen (Plane project `FZN`, repo `romangzz/finzen`). See
> [Components](#components) and [The worker](#the-worker).

## Principles

1. **Humans decide what, agents decide how.** Scope and acceptance criteria are
   fixed before a task reaches an agent. An agent never guesses past an
   ambiguous requirement; it blocks.
2. **WIP = 1.** Ollama serves one model and one request at a time
   (`OLLAMA_MAX_LOADED_MODELS=1`, `OLLAMA_NUM_PARALLEL=1`), so the cycle is
   strictly sequential. Each task starts from code that already contains the
   previous one.
3. **Machines gate correctness, humans gate quality.** Tests, lint and CI
   decide whether a task is done. A human looks at the result once per sprint.
4. **Everything is bounded.** Every loop has a retry budget. When it runs
   out, the task goes to `Blocked`. Nothing spins forever.
5. **State lives in the planner, code lives in git.** An agent can be killed
   and restarted at any point and resume from Plane + GitHub state.

## Components

| Component | Where | Role |
|---|---|---|
| **Plane** (Community Edition) | `apps/plane/`, `plane.home.romangzz.com` (own login) | Task planner: work items, Cycles (sprints), states, comments. REST API + MCP server. (Its Pages aren't exposed by the CE API, so the spec lives in the repo, see Phase 1.) |
| **Planning agent** | your workstation: `finzen-plan` | OpenCode + Plane MCP, agent `finzen-planner`; writes the spec docs and work items with you |
| **agent-worker** | `apps/agent-worker/` (single pod) | Orchestrator (`files/worker.py`) that runs the cycle; OpenCode as the coding engine |
| **Ollama** | `apps/ollama/`, `ollama-service.ai.svc.cluster.local:11434` | Serves the developer and reviewer models (both GPUs; 32k default, `qwen3.8:64k` on demand for long sessions) |
| **GitHub** | Project repository | Code, branches, PRs, CI. Delivery target |
| **ntfy** | `apps/media/ntfy.yaml`, `ntfy-service.media` | Push notifications to the human |
| **Loki / Grafana** | `apps/monitoring/` | Full agent logs (collected by Alloy automatically) |

Security boundary: the worker pod is the sandbox, so the agent runs without
permission prompts. The pod is not privileged, has no hostPath and
`automountServiceAccountToken: false`. A NetworkPolicy limits egress to Ollama,
Plane, GitHub and package registries. Its GitHub token is fine-grained and
scoped to the one project repo. Its Plane token is scoped to the one project.
Both are `SopsSecret`s (`*.sops.yaml`, see docs/secrets-migration.md).

## Phases

```
 Phase 1            Phase 2               Phase 3                    Phase 4
 Specification ──►  Refinement      ──►   Autonomous cycle    ──►    Sprint review
 (human)            (human + agent)       (agent only)               (human)
```

### Phase 1: Specification (human)

The human writes, with the planning agent, **in the project repo** (merged to
`main` through a normal PR, since `main` is protected):

- **`docs/prd.md`**: problem, users, goals, non-goals, features.
- **`docs/architecture.md`**: stack, modules, data model, conventions,
  constraints (e.g. "no new dependencies without a work item").
- **Project `AGENTS.md`** in the repo: how to build, test and lint, plus code
  conventions. The agent reads it at the start of every task.

These are the source of truth. If code and spec disagree, the agent blocks.
It does not pick one.

### Phase 2: Refinement (human + planning agent, interactive)

The planning agent (on the workstation, connected to Plane via MCP) reads the
spec and proposes work items. The human challenges, splits and approves them.

**Work item template**

```
Title:        <verb> <outcome>            e.g. "Add JWT login endpoint"
Context:      why it exists; link to the PRD/architecture section
Acceptance:   - checkable statements, each mapped to at least one test
Scope:        files/modules expected to change (≤ 3–5)
Out of scope: what must NOT be done in this task
Depends on:   other work items (Plane relations)
Size:         S   (anything larger gets split)
```

**Definition of Ready**: an item can move to `Ready` only if:

- [ ] Every acceptance criterion is testable.
- [ ] Size is S (roughly one focused session of work).
- [ ] Dependencies are linked.
- [ ] Nothing in it contradicts the PRD or architecture.

Approved items go to `Ready` and are added to the active **Cycle**
(sprint `<n>`). Before the cycle starts, the human creates branch `sprint/<n>`
from `main`. Alternatively, the worker creates it when the first task begins.

### Phase 3: Autonomous development cycle (agent only)

#### States

```
 Ready ──► Analyzing ──► In Progress ──► In Review ──► Done
              │             ▲    │            │
              │             └────┘ tests fail │ changes requested
              │            (≤ 3 attempts)     └──► In Progress (≤ 3 rounds)
              ▼                                         │
           Blocked ◄────── budget exceeded / ambiguity ─┘
```

Plane states: `Backlog`, `Ready`, `Analyzing`, `In Progress`, `In Review`,
`Done`, `Blocked`. Only the worker moves items from `Ready` onward. Only the
human moves items out of `Blocked`.

#### Steps

| # | Step | Agent action | Recorded in Plane |
|---|---|---|---|
| 1 | **Pick** | Take the highest-priority `Ready` item in the active Cycle whose dependencies are all `Done` | State → `Analyzing` |
| 2 | **Analyze** | Read the item, linked spec sections, project `AGENTS.md` and relevant code. Write an implementation plan. If acceptance criteria are ambiguous or conflict with the spec → **Blocked** | Comment: plan |
| 3 | **Implement** | Branch `task/<id>` from `sprint/<n>`. Write code **and** tests. Run tests + lint locally; on failure, fix and retry | State → `In Progress`; comment per attempt |
| 4 | **Review** | Reviewer pass (separate prompt, preferably a different model) checks the diff against acceptance criteria, scope/out-of-scope, architecture and AGENTS.md conventions. Verdict: `approve` or `changes requested` with findings | State → `In Review`; comment: verdict + findings |
| 5 | **Fix** | Address every finding, re-run tests, back to step 4 | Comment: what changed |
| 6 | **Deliver** | Push and open a PR `task/<id>` → `sprint/<n>` (description: item link, plan, review verdict). When GitHub CI is green → **auto-merge** (squash), delete the branch | Comment: PR link; State → `Done` |
| 7 | **Next** | Return to step 1. When no eligible `Ready` items remain → Cycle finished | ntfy: cycle summary |

#### Budgets

| Budget | Limit | On exhaustion |
|---|---|---|
| Test/lint attempts per implementation round | 3 | Blocked |
| Review rounds | 3 | Blocked |
| Wall-clock per task | e.g. 2 h | Blocked |
| CI failures after PR | 2 fix attempts | Blocked |

#### Blocked protocol

1. Push the work-in-progress branch (never discard work).
2. Comment on the item: what was attempted, the exact failure or ambiguity,
   and what the agent needs from the human.
3. State → `Blocked`, ntfy notification.
4. Continue with the next eligible item. Items that depend on the blocked one
   stay ineligible.

#### Models

- **Developer**: the strongest coding model available in Ollama that fits
  both GPUs with the 32k default context (`qwen3.8:64k` is available for
  unusually long sessions, at the cost of latency).
- **Reviewer**: a different model family when possible, so it doesn't share
  the developer's blind spots. Swapping models costs seconds per task, which is
  acceptable because the cycle is sequential.
- While the worker is active, Open WebUI and Hermes requests queue behind it.
  If that matters, restrict the worker to working hours.

#### Hard rules for agents

- Never push to `main` or `sprint/<n>` directly. Only PRs.
- Never change files outside the item's scope without explaining why in the
  review comment. The reviewer rejects unexplained scope creep.
- Never edit acceptance criteria, the PRD or the architecture. Block instead.
- Never commit secrets. Never disable, skip or weaken tests to get green.
- Every task leaves the `sprint/<n>` branch green.

### Phase 4: Sprint review (human, once per cycle)

1. **Plane Cycle summary**: done vs. blocked, any trends.
2. **Integration PR `sprint/<n>` → `main`**. This is the single human quality
   gate. Review the aggregate diff, run the app, merge or request fixes. Fixes
   become new work items for the next cycle.
3. **Resolve `Blocked` items**: clarify, split or re-scope, then set them back
   to `Ready` (or move them to the next cycle).
4. **Retro**: every mistake the agent repeated becomes a rule in the project
   `AGENTS.md` or in the developer/reviewer prompts. This is how the system
   improves between sprints.

## Observing and controlling

| Need | Where |
|---|---|
| Progress at a glance | Plane board / Cycle view |
| Why a task did what it did | Item comments (plan, attempts, review verdicts) and the PR |
| Full trace | Grafana → Loki, namespace of `agent-worker` |
| Interruptions | ntfy: only `Blocked`, cycle finished, worker crash |
| Pause | Set `replicas: 0` in `apps/agent-worker/deployment.yaml` and merge (scaling with `kubectl` alone is undone by ArgoCD selfHeal). Items left mid-flight go back to Ready on the next start. Alternatively, end the Cycle: the worker only picks items from a cycle whose dates include today |
| Redirect a task | Comment on the item and move it back to `Ready`; the worker reads all comments during Analyze |

## Branching summary

```
main ──────────────────────────────────────────────●── (human merges at sprint review)
  └─ sprint/<n> ──●────────●────────●──────────────┘
                  ↑        ↑        ↑
          task/<id-1>  task/<id-2>  task/<id-3>   (agent PRs, auto-merged on green CI)
```

## The worker

`apps/agent-worker/` (homelab repo). One pod, one item at a time.

| Piece | What |
|---|---|
| `files/worker.py` | The orchestrator (Python stdlib). Implements Phase 3: picks the next Ready item of the **active cycle** (dates include today) whose `Depends on:` items are Done, then analyze → implement → review → deliver, with every step as a Plane comment |
| `files/prompts/` | `analyst` (read-only, writes the plan, ends `STATUS: OK` / `STATUS: BLOCKED: …`), `developer` (edits + runs `task ci`), `reviewer` (read-only, ends `VERDICT: APPROVE` / `VERDICT: CHANGES`) |
| `files/opencode.json` | Agent definitions and optimized Ollama profiles. Developer: `north-mini-code-1.0:agent32k`; analyst + reviewer: `qwen3.8:32k` (different families, so review isn't the same blind spots). 32k context / 16k output: reasoning models ran out at 8k, but 32k output on a 32k window left no room for the prompt. `qwen3-coder:agent32k` and `gpt-oss:agent32k` are available as selectable alternatives |
| `files/bootstrap.sh` | Init container: installs pinned, sha256-verified opencode, gh, task, golangci-lint and a standalone Python onto the volume (cached across restarts) |

Guarantees the orchestrator enforces itself (it does not trust the agents):
`task ci` is re-run by the orchestrator after every developer attempt; any
change to `.github/`, `AGENTS.md`, `docs/prd.md` or `docs/architecture.md`
blocks the item; the GitHub PR's CI must be green before the squash-merge
into `sprint/<cycle>`.

Delivery: branch `task/FZN-<n>` → PR into `sprint/<cycle-name-slug>` (created
from `main` on first use) → wait for CI → squash-merge. `sprint/*` branches
can't be force-pushed or deleted (ruleset `protect-sprint-branches`); delete
one after its sprint is merged by temporarily disabling that ruleset, or keep
it as history.

Notifications: ntfy topic `finzen-agent` (`https://ntfy.home.romangzz.com/finzen-agent`):
item done (low), item blocked (high), cycle finished (high).

Security: non-root, read-only root filesystem, no service-account token,
NetworkPolicy (no ingress; egress only to DNS, Ollama, Plane API, ntfy and
public HTTPS). Tokens are files read by the orchestrator and stripped from
the agents' environment. That is not a hard boundary (agent-written code
runs in the same container), so the real limit is token scope: the GitHub
token is fine-grained to `romangzz/finzen` only, whose `main` is PR-only with
required CI.
