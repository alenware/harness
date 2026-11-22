# CI rules

Several models write code in this repository. CI is what makes their work
comparable: the same checks, whoever wrote the change. An agent's statement that
something works does not count; a green check does.

## Checks on every pull request

Workflow [`ci.yml`](../.github/workflows/ci.yml):

| Job | Runs on | Command | Fails when |
|---|---|---|---|
| `lint` | Linux | `uv run ruff check .` and `uv run ruff format --check .` | a lint rule is broken or a file is not formatted |
| `typecheck` | Linux | `uv run mypy` | a type error in `src` or `tests` (strict mode) |
| `test` | Linux and Windows | `uv run pytest -m "not docker"` | a fast test fails on either system |
| `integration` | Linux | builds `docker/Dockerfile` if it exists, then `uv run pytest --cov --cov-fail-under=85`, then `uv run harness tasks validate --all --runner docker` if tasks exist | a test fails, coverage is under 85 %, a docker-marked test cannot run, or a task is invalid |
| `ci-ok` | Linux | checks the four results | any job above did not succeed |

Workflow [`guard.yml`](../.github/workflows/guard.yml):

| Job | Fails when |
|---|---|
| `guard` | the pull request changes a guarded file and does not carry the label `human-approved` |

`ci-ok` and `guard` are the two checks that branch protection requires.

Dependencies are installed with `uv sync` in locked mode (`UV_LOCKED=1`): a
`pyproject.toml` that does not match `uv.lock` fails the job.

## Rules of the `main` branch

- No direct push. Every change arrives through a pull request.
- `ci-ok` and `guard` must be green, on a branch that is up to date with `main`.
- Linear history: squash or rebase, no merge commits.
- No force push and no deletion of `main`.
- The rules apply to administrators too.
- Approvals required: 0. The repository has one human, and GitHub does not let
  the author of a pull request approve it. The review by a second model is
  recorded in the pull request instead (see AGENTS.md, "Review").
- A human merges. Agents do not merge and do not enable auto-merge.

## Guarded files

```
.github/**
AGENTS.md  CLAUDE.md  GEMINI.md
ruff.toml  mypy.ini
src/harness/contracts.py
docs/phases/NN-*.md        (the numbered specs)
```

These define what "correct" means: the checks, the rules, the contracts and the
specs. An agent that could edit them could make any change pass. So:

- A phase pull request must not touch them.
- To change one, open a pull request that changes only that, and explain why.
  The human reads it and adds the label `human-approved`. Then `guard` passes.
- `guard` runs from the `main` branch version of the workflow
  (`pull_request_target`), so a pull request cannot switch it off. It reads only
  the list of changed files and never runs code from the pull request.

Three settings are kept out of `pyproject.toml` on purpose, so that agents can
edit dependencies without being able to loosen checks: lint rules are in
`ruff.toml`, type rules in `mypy.ini`, and the coverage threshold in `ci.yml`.

## What CI does not check

- **Runs with a real model.** They cost money and are not repeatable. They are
  the `[manual]` acceptance items, done by the human.
- **Whether tests are good.** A test that cannot fail still raises coverage. The
  reviewing model is asked to look for this (docs/phases/review-prompt.md).
- **Who added the label.** Agents work with the human's GitHub credentials, so
  technically they could add `human-approved`. AGENTS.md forbids it; the human
  should look at the label history of a pull request that touches guarded files.
- **Suppressions inside the code.** `# type: ignore` and `# noqa` pass CI.
  The rule is that each one is listed under "deviations" in the pull request.

## Running the checks locally

```bash
uv sync
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest -m "not docker"
uv run pytest --cov --cov-fail-under=85
```

For the docker-marked tests (from phase 2 on), build the image first with
`uv run harness image build`. Without the image they are skipped locally; in CI
they are mandatory.

## Changing these rules

This file and the workflows are guarded. A change to them is its own pull
request with the label `human-approved`. Branch protection itself is set in the
repository settings, not in a file.
