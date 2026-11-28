# Rules for agents working in this repository

This file is for any coding agent (Codex, Claude Code, Gemini CLI, opencode or
another). The project is built in phases, and a different model may build each
phase. Nothing you need is in a chat history: it is all in the repository.

Guarded file: do not edit it in a phase PR.

## What this project is

An agent harness: it gives a coding agent a task, lets it edit a workspace, and
judges the result with deterministic gates (protected files, hidden tests, type
check, Hypothesis properties, coverage-guided fuzzing). Two backends solve the
same tasks under the same gates: a native Python loop and opencode. An eval
runner measures both. Design: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Dev3pack coordination

For work under `poc/dev3pack/`, start with the
[Dev3pack redesign brief](poc/dev3pack/plan/BRIEF.md). Read the latest
claims and decisions in
[coordination issue #13](https://github.com/alenware/harness/issues/13).

### Ownership

- **Shared interface.** Person A + Claude draft the account layouts, candidate
  interface, rule format, and counterexample encoding in `poc/dev3pack/plan/`.
  Both humans agree on interface changes and record the decision in issue #13
  before either implementation changes.
- **Off-chain work.** Person A + Claude own the Python preparer, replay tooling,
  TypeScript client in `poc/dev3pack/program/client/`, and the integration run
  and demo evidence.
- **Solana.** Person B + Codex own the program, LiteSVM tests, escrow, and
  dispute logic. A owns generation of the Rust property and B owns the
  on-chain consumer. B signs off on technical claims and handles devnet
  deployment, wallets, and keys by hand.

A + Claude can draft the interface while B + Codex measure a minimal dispute
in LiteSVM. Link the merged interface PR and the compute result, including the
transaction budget and resulting design choice, in issue #13 before building
the dependent pieces.

Use the other model for technical review (Claude reviews Codex and vice versa).
The GitHub code owner is `@alenware`. An authorized human
maintainer merges after review and checks.

### Claims, updates, and handoffs

1. Check issue #13 and open PRs before editing. Post a claim using the format
   below. If claims overlap, agree on one writer with the accountable human
   before editing shared files.
2. Use a separate branch and open a focused PR against `hackathon/dev3pack-poc`.
   Link issue #13 from the PR and put acceptance commands and results in the PR.
3. Update issue #13 when a PR opens, a blocker or decision comes up, or work is
   ready for handoff. Link the relevant PR or commit and evidence. Name the
   next owner and action when handing off.

```text
Task | accountable human and agent | status | paths | branch or PR | next step | blocker or decision
```

## Before you write code

Read, in this order:

1. This file.
2. [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
3. [docs/phases/README.md](docs/phases/README.md): the phase list and what each one depends on.
4. [docs/phases/STATUS.md](docs/phases/STATUS.md): what is done, and notes left by the previous builder.
5. The spec of your phase in `docs/phases/`.
6. [src/harness/contracts.py](src/harness/contracts.py): the types you must build against.

Start a phase only if every phase it lists under "Preceded by" is marked `merged`
in STATUS.md. If one is not, stop and say so.

## Working rules

1. **One phase, one branch, one pull request.** Branch name: `phase/NN-short-name`.
   Never push to `main`.
2. **Stay inside the phase.** Change only the paths the spec lists under
   "Allowed paths". If the phase cannot be done without touching another path,
   stop and report it instead of touching it.
3. **Guarded files.** Do not change these in a phase PR:
   `.github/**`, `AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, `ruff.toml`, `mypy.ini`,
   `src/harness/contracts.py`, and the numbered spec files `docs/phases/NN-*.md`.
   CI rejects a PR that changes them unless a human added the `human-approved`
   label. Never add that label yourself. If a contract or a spec is wrong, open
   a separate small PR that changes only that, explain why, and wait.
4. **Do not weaken a check to make it pass.** No `# type: ignore`, `# noqa`,
   `skip`, `xfail`, lowered threshold or deleted test without a comment that
   gives the reason, and list each one under "Deviations" in the PR.
5. **Tests come with the code.** Every public function has a test. A bug you fix
   gets a test that fails without the fix.
6. **No network and no real model in tests.** Tests use scripted fakes. Runs
   against a real model cost money and are done by the human (items marked
   `[manual]` in the specs).
7. **Secrets.** Never read, print or copy API keys. Configuration comes from the
   environment variables in `.env.example`. Do not read `~/.config/opencode`.
8. **Dependencies.** Add one only if the spec names it or you justify it in the
   PR. Commit `uv.lock` with it.
9. **Hidden verification stays hidden.** Text sent to the agent under test
   (`GateResult.summary`, `feedback`, `counterexample`) must never contain the
   source of hidden tests. Full logs go in `GateResult.detail`.
10. **If something is unclear, do not guess silently.** Choose the simplest
    reading, write it under "Deviations", and continue.

## Commands

```bash
uv sync                                   # install
uv run ruff check .                       # lint
uv run ruff format --check .              # format check (fix with: uv run ruff format .)
uv run mypy                               # types, strict
uv run pytest -m "not docker"             # fast tests, any OS
uv run pytest --cov --cov-fail-under=85   # all tests; docker-marked ones need the gates image
```

All five must pass before you open the PR. CI runs the same commands
([docs/CI.md](docs/CI.md)).

## Definition of done for a phase

- Every item under "Acceptance" in the spec passes. Items marked `[CI]` are
  checked by commands; paste the command output in the PR. Items marked
  `[manual]` need the human: list them as pending, do not claim them.
- The five commands above pass locally and the `ci-ok` check is green.
- `docs/phases/STATUS.md` is updated in the same PR: status, model that built
  it, and handoff notes (what the next builder must know, in ten lines or less).
- The PR description uses the template: goal, acceptance, claim, deviations.

## Report format

Finish with this, in the PR description:

```
goal:        one sentence, from the spec
acceptance:  each acceptance item with pass / fail / pending-manual and the evidence
claim:       what you say is true now, and how you checked it
deviations:  anything you did differently from the spec, and why (or "none")
model:       the model and tool that built this
```

Say plainly what you did not verify. A claim without evidence is treated as not done.

## Review

The reviewer must be a different model from the builder. The reviewer checks the
acceptance items by running them, not by reading the claim, and tags findings
`[blocker]`, `[should-fix]` or `[note]`. At most two fix-and-recheck rounds; after
that the human decides.

## Style

- Python 3.12, standard library first, type hints everywhere, `pathlib` for paths.
- Code and docs in English. Short functions, plain names, comments only for why.
- Windows and Linux both matter: no shell strings, pass commands as lists; no
  hard-coded `/` paths outside containers.
