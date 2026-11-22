# harness

An agent harness for coding tasks: it gives a coding agent a task, lets it edit
a copy of a repository, and judges the result with checks that do not depend on
a model. If a check fails, the agent gets a small counterexample and tries again.

**Status: under construction.** Phase 0 of 9 is done (project setup, the shared
types, and CI). Nothing below runs yet except the checks of the repository
itself. Progress: [docs/phases/STATUS.md](docs/phases/STATUS.md).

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
