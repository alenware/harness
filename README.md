# harness

An agent harness for coding tasks: it gives a coding agent a task, lets it edit
a copy of a repository, and judges the result with checks that do not depend on
a model. If a check fails, the agent gets a small counterexample and tries again.

**Status: under construction.** Phases 0 to 6 of 9 are merged: the five gates,
the Docker sandbox, three tasks, the trial loop and both backends (native loop
and opencode) run today. The eval runner and the report (phases 7 and 8) are
not started. Progress: [docs/phases/STATUS.md](docs/phases/STATUS.md).

We are also entering this project in the Dev3pack hackathon with a proof of
concept on Solana; see [Dev3pack](#dev3pack) below.

## The idea

Code written by a model often passes the example tests and still breaks on
inputs nobody listed. This project measures how often, by adding two checks
after the tests:

- **Property-based tests** ([Hypothesis](https://hypothesis.readthedocs.io)):
  a rule that must hold for every input, tried on many generated inputs.
- **Fuzzing** ([Atheris](https://github.com/google/atheris)): generated inputs
  guided by which lines of code they reach, to find crashes.

```
task ──► agent (native loop | opencode) ──► edited workspace ──► gates ──► verdict
             ▲                                                     │
             └──────── counterexample, up to N rounds ◄────────────┘
```

The checks ("gates") run in this order and stop at the first failure:
protected files untouched, hidden tests, type check, properties, fuzzing.

Two agents solve the same tasks under the same gates: a small loop written in
Python against a chat-completions API, and [opencode](https://opencode.ai). The
report compares them.

## Layout

| Path | Contents |
|---|---|
| [AGENTS.md](AGENTS.md) | Rules for any coding agent that works on this repository |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Design: gates, tasks, the trial loop, backends |
| [docs/phases/](docs/phases/README.md) | The nine build phases, each with a spec, acceptance checks and a prompt |
| [docs/CI.md](docs/CI.md) | What CI checks and the rules of the `main` branch |
| [src/harness/contracts.py](src/harness/contracts.py) | The types every phase builds against |
| [tasks/](tasks/) | The coding tasks the agents solve |
| [poc/dev3pack/](poc/dev3pack/plan/BRIEF.md) | The Dev3pack hackathon proof of concept (see below) |

## Dev3pack

A program on Solana can't run the gates, so today it has to trust whoever
reports the result. The proof of concept in `poc/dev3pack/` explores how to pay
for code without that trust:

| Path | Contents |
|---|---|
| [program/](poc/dev3pack/program/README.md) | `harness_attest`, an Anchor program that records gate results and pays a bounty from escrow, tested in LiteSVM, plus a TypeScript client. Not deployed yet |
| [snapshot/](poc/dev3pack/snapshot/README.md) | One digest for the exact candidate tree |
| [review/](poc/dev3pack/review/README.md) | A Rust tool that rebuilds the diff, applies fixed rules and writes evidence |
| [robotics/](poc/dev3pack/robotics/README.md) | `speed-limiter`, a robot control task with a planted bug that only a property catches |
| [plan/](poc/dev3pack/plan/BRIEF.md) | The redesign brief (in Spanish): pay unless someone proves the code fails, with a dispute window |
| `deck/`, `pitch/`, `prototype/` | Slides, pitch page and visual prototype |

The redesign is a proposal; the brief says what exists and what doesn't.
Coordination and ownership for this work are in [AGENTS.md](AGENTS.md) and
[issue #13](https://github.com/alenware/harness/issues/13).

## Development

Needs [uv](https://docs.astral.sh/uv/). Docker is needed from phase 2 on.

```bash
uv sync
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
```

## How it is built

Each phase is one pull request and can be built by a different model. A spec
fixes what to build and how to prove it works, a second model reviews the
result, and CI applies the same checks to all of them. See
[docs/phases/README.md](docs/phases/README.md).
