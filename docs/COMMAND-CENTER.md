# Command center brief

For the session that coordinates the branches of this repository. It does not
build phases. It reads the state, finds conflicts between branches, and brings
decisions to the human. Rules for every agent: [AGENTS.md](../AGENTS.md).

The snapshot at the end of this file goes stale. Trust the commands under
"How to read the state", not the snapshot.

## Where things are

| What | Location |
|---|---|
| Repository on GitHub | `https://github.com/alenware/harness` (private) |
| Main checkout | `C:\Users\alenw\OneDrive\Desktop\harness` |
| Extra worktree, docs branch | `C:\Users\alenw\OneDrive\Desktop\harness-cc` (remove after its PR merges) |
| Plan: phases and dependencies | [docs/phases/README.md](phases/README.md) |
| State of each phase and handoff notes | [docs/phases/STATUS.md](phases/STATUS.md) |
| Spec, acceptance checks and prompt per phase | `docs/phases/NN-*.md` |
| Prompt for the reviewing model | [docs/phases/review-prompt.md](phases/review-prompt.md) |
| CI checks and `main` branch rules | [docs/CI.md](CI.md) |
| Design | [docs/ARCHITECTURE.md](ARCHITECTURE.md) |
| Shared types (guarded) | [src/harness/contracts.py](../src/harness/contracts.py) |

Open the command center in the main checkout:

```powershell
cd "C:\Users\alenw\OneDrive\Desktop\harness"
```

## The plan

```text
P0 -> P1 --+
   -> P2 --+-> P3 -> P4 -> P5 --+
                         -> P6 --+-> P7 -> P8
```

| Phase | Builds | Preceded by | Can run beside | Needs the human for |
|---|---|---|---|---|
| 0 | Scaffold, contracts, CI | - | - | - |
| 1 | Gate core: protected, tests, types, `harness gate` | 0 | 2 | - |
| 2 | Docker sandbox, `harness image` | 0 | 1 | one manual run on Docker Desktop |
| 3 | Hypothesis and Atheris gates | 1, 2 | - | - |
| 4 | Three tasks and the trial loop | 3 | - | - |
| 5 | Native backend | 4 | 6 | one real-model run (costs money) |
| 6 | opencode backend | 4 | 5 | eight open questions about opencode 2.0.5, one real run |
| 7 | Eval runner, statistics, report | 5, 6 | - | - |
| 8 | Ten tasks, pilot, publication | 7 | - | starting the paid pilot |

A phase may start only when every phase before it is `merged` on `main`.

## How to read the state

Run these read-only commands; do not rely on memory or on this file.

```powershell
git -C "C:\Users\alenw\OneDrive\Desktop\harness" fetch --prune
```

```powershell
git -C "C:\Users\alenw\OneDrive\Desktop\harness" worktree list
```

```powershell
git -C "C:\Users\alenw\OneDrive\Desktop\harness" status -sb
```

```powershell
gh pr list --repo alenware/harness --state open
```

```powershell
gh pr checks 2 --repo alenware/harness
```

To read a file from a branch without checking it out:

```powershell
git -C "C:\Users\alenw\OneDrive\Desktop\harness" show origin/main:docs/phases/STATUS.md
```

## What the command center may and may not do

May:

- Read any branch, pull request, CI log and file.
- Send the review prompt to a model that did not build the phase.
- Tell the human the merge order and which files will conflict.
- Hand a builder a rebase or a fix inside its own phase.

May not, without the human saying so for that action:

- Merge a pull request, or enable auto-merge.
- Add the `human-approved` label.
- Change a guarded file (`.github/**`, `AGENTS.md`, `CLAUDE.md`, `GEMINI.md`,
  `ruff.toml`, `mypy.ini`, `src/harness/contracts.py`, `docs/phases/NN-*.md`).
- Switch the branch of a checkout where another agent has uncommitted work.
  Check `git status` first; use `git worktree add` for a second branch.
- Start a run against a real model.

## Checklist before a phase PR merges

1. `ci-ok` and `guard` are green and the branch is up to date with `main`.
2. The changed files are all inside the "Allowed paths" of the spec.
3. A different model ran [review-prompt.md](phases/review-prompt.md) and its
   verdict is in the pull request. No open `[blocker]`.
4. STATUS.md in the PR has the status, the builder model and handoff notes.
5. `[manual]` items are listed as pending, not claimed.
6. The human merges, with squash.

## Known collisions between phases 1 and 2

Both edit `src/harness/cli.py` and `docs/phases/STATUS.md`, and both create
`src/harness/runners/__init__.py`. Whichever merges second must rebase on `main`
and resolve these three files. Its builder does the rebase.

Phase 2 was built before phase 1 merged, so `harness gate --runner docker` does
not exist yet. The phase 3 spec already assigns it to phase 3.

## Snapshot on 2026-11-22

- `main` is at phase 0 plus the branch-protection note (PR #1, merged).
- Phase 1: PR #2 open from `phase/01-gate-core`, built by Gemini 4 Neon
  (Antigravity). `ci-ok` and `guard` green, mergeable. **Not reviewed by a
  second model yet.**
- Phase 2: branch `phase/02-docker-sandbox` is checked out in the main checkout
  with uncommitted changes (`docker/`, `.dockerignore`, `cli.py`, STATUS.md).
  Not pushed, no pull request. Do not switch branches there.
- Phases 3 to 8: not started. Phase 3 waits for both 1 and 2.

Next decisions for the human: who reviews PR #2, and which of phases 1 and 2
merges first (phase 1 is further along, so phase 2 would do the rebase).
