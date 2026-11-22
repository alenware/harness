# Architecture

## The idea

The gates are a Python package that knows nothing about the agent. A backend
only produces a changed workspace. The same gates judge every backend, and the
same loop sends failures back.

```
task ──► backend (native | opencode) ──► changed workspace ──► gates ──► verdict
             ▲                                                    │
             └───── failure: minimal counterexample (max N rounds) ┘
```

## Modules

| Module | Phase | Job |
|---|---|---|
| `harness.contracts` | 0 | Shared types. Fixed. |
| `harness.tasks` | 1 | Load `task.toml` into a `Task`. |
| `harness.workspace` | 1 | Copy a task's `repo/` into a fresh workspace; lay an overlay over it. |
| `harness.runners.local` | 1 | `Runner` that starts host processes. For tests and quick checks. |
| `harness.gates` | 1, 3 | The five gates and the pipeline that runs them in order. |
| `harness.runners.docker` | 2 | `Runner` that runs each command in a container: no network, CPU, memory and time limits. |
| `harness.trial` | 4 | One trial: backend turn, gates, feedback, repeat. Same code for every backend. |
| `harness.loop`, `harness.backends.native` | 5 | The native agent loop over an OpenAI-compatible API. |
| `harness.backends.opencode`, `opencode/` | 6 | Drives `opencode run`; workspace template. |
| `harness.eval` | 7 | Runs task × backend × trial, statistics, report. |

## Gates

Run in this order, cheap to expensive, and stop at the first one that does not pass.

| Gate | Checks | Fails when |
|---|---|---|
| `protected` | Files matching `Task.protected` | One differs from `repo/`, is missing, or a new one appeared |
| `tests` | `hidden/tests/` with pytest | Any test fails |
| `types` | `mypy --strict` on `Task.source_paths` | Any type error |
| `properties` | `hidden/properties/` with Hypothesis, fixed profile | A property is falsified |
| `fuzz` | `hidden/fuzz/*.py` with Atheris, fixed runs and seed | A crash or failed assertion |

A gate returns a `GateResult`. `Status.ERROR` means the harness could not judge
(Docker down, a timeout in the harness itself, a broken hidden test). It is
never the agent's fault and is reported apart from failures.

Hidden files are copied into `<workspace>/.harness/` only while a gate runs and
are removed afterwards, also when the gate raises. The agent never has them.

Atheris has no Windows build. Real gate runs happen in the Linux image through
`DockerRunner`. The image uses Python 3.12 and Atheris 3.1.0 (wheels exist for
CPython 3.12 and 3.13 on manylinux x86_64).

## Task layout

```
tasks/NN-name/
├── task.toml
├── instruction.md        what the agent is asked to do
├── repo/                 starting files; the workspace is a copy of this
├── oracle/               reference solution, files laid over repo/
├── planted/              a solution with one planted bug (passes `tests`, fails later)
└── hidden/
    ├── tests/            pytest files
    ├── properties/       pytest files that use Hypothesis
    └── fuzz/             one Atheris target per file
```

`task.toml`:

```toml
id = "01-truncate-utf8"
title = "Truncate a string to a byte budget"

[workspace]
protected = ["tests/**", "pyproject.toml"]   # globs, relative to the workspace
source_paths = ["src"]                        # what the types gate checks

[gates]
order = ["protected", "tests", "types", "properties", "fuzz"]

[gates.properties]
max_examples = 200
seed = 0

[gates.fuzz]
runs = 200000          # the budget that decides; fixed so results repeat
max_seconds = 30       # safety cap only
seed = 1

[planted]
fails_at = "fuzz"      # the gate that must catch the planted bug

[limits]
max_steps = 40
max_seconds = 600
max_cost_usd = 0.0     # 0 = no cost limit
max_gate_rounds = 3
```

Every key except `id` has the default shown in `contracts.Task` and `contracts.Budget`.

A task is valid when: the oracle passes every gate, the untouched `repo/` fails,
and the planted solution passes `tests` and fails at `planted.fails_at` with a
counterexample. `harness tasks validate` checks this and CI runs it.

## Trial loop (`harness.trial`)

```
workspace = copy of task.repo_dir
turn = backend.start(task, workspace, budget, out_dir)
repeat up to budget.max_gate_rounds:
    verdict = run gates
    if verdict.passed            -> RESOLVED
    if verdict.infra_error       -> INFRA_ERROR
    if turn stopped on a limit   -> BUDGET
    if no rounds left            -> FAILED
    turn = backend.resume(turn.session, verdict.feedback(), ...)
```

The backend never sees `task.hidden_dir`. Feedback is `Verdict.feedback()` and nothing else.

## Backends

**Native.** A loop over an OpenAI-compatible chat-completions endpoint with four
tools: `view`, `str_replace`, `write_file`, `bash`. Paths are confined to the
workspace, `bash` goes through a `Runner`, output is truncated, and the
trajectory is appended to disk after every step. Configured only by the
environment variables in `.env.example`.

**opencode.** Copies the `opencode/` template into the workspace and runs
`opencode run --standalone --auto --format json`. A later round uses
`--session <id>`. Verification does not depend on opencode plugins: the trial
loop does it from outside. Facts and open questions about opencode v2:
[opencode-notes.md](opencode-notes.md).

## Output of a trial

```
runs/<run-id>/<task-id>/<backend>/trial-<n>/
├── record.json          RunRecord
├── trajectory.jsonl     one line per step
├── gates/round-<r>.json Verdict, with GateResult.detail
└── workspace/           final state
```

## Exit codes

`0` success, `1` the thing checked failed, `2` usage or infrastructure error.
