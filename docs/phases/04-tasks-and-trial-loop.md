# Phase 4: Tasks and trial loop

## Goal

Three real tasks that are proven valid, and the loop that runs one trial with
any backend: agent turn, gates, feedback, repeat.

## Preceded by

Phase 3.

## Allowed paths

```
tasks/01-*/**  tasks/02-*/**  tasks/03-*/**
src/harness/validate.py
src/harness/trial.py
src/harness/records.py
src/harness/backends/__init__.py
src/harness/backends/scripted.py
src/harness/cli.py                  (`tasks` and `run` subcommands only)
tests/test_validate.py  tests/test_trial.py  tests/test_records.py  tests/test_tasks_dir.py
docs/TASKS.md
docs/phases/STATUS.md
```

## Spec

**Tasks.** Three tasks in the layout of docs/ARCHITECTURE.md. Pure Python, no
dependencies, each about input handling, where fuzzing pays:

1. `01-truncate-utf8`: truncate text to a byte budget without splitting a character.
2. `02-rle-codec`: run-length `encode` and `decode`; `decode(encode(x)) == x`
   for every `bytes`, and `decode` rejects malformed input with `ValueError`.
3. `03-query-string`: parse and build URL query strings with percent-encoding;
   `parse(build(pairs)) == pairs`, and `parse` never raises anything but `ValueError`.

For each task: `instruction.md` states the behaviour precisely enough that a
careful reader could pass the hidden gates without seeing them (edge cases
named, error type named). `repo/` has a stub that raises `NotImplementedError`,
a `pyproject.toml`, and two or three visible example tests under `tests/`
(protected). `planted/` holds a believable bug of the kind a model writes: it
passes `hidden/tests` and fails at the gate named in `planted.fails_at`. At
least one task is caught by `properties` and at least one only by `fuzz`.

**`harness.validate`**

- `validate_task(task, runner_factory) -> ValidationReport` runs three checks,
  each in a fresh workspace: oracle passes all gates; untouched `repo/` fails;
  planted passes `tests` and fails exactly at `planted.fails_at` with a
  non-empty counterexample (a task with no `planted/` directory fails
  validation unless `planted.fails_at` is absent).
- A `Status.ERROR` anywhere makes the task invalid, with the reason.

**`harness.records`**: `RunRecord` and `Verdict` to and from JSON, losslessly
(paths as strings, enums as values). `write_record`, `read_record`.

**`harness.trial`**

```python
def run_trial(
    task: Task, backend: Backend, runner_factory: Callable[[Path], Runner],
    out_dir: Path, *, trial: int = 0, model: str = "",
) -> RunRecord
```

- Implements the loop in docs/ARCHITECTURE.md exactly. The workspace is
  `out_dir / "workspace"`. Writes `gates/round-<r>.json` after each gate round
  and `record.json` at the end.
- `budget.max_gate_rounds` counts gate rounds: with 3, the backend gets at most
  one `start` and two `resume` calls.
- The time budget covers the whole trial; each turn gets what is left.
- An exception from the backend, or `StopReason.ERROR`, ends the trial as
  `INFRA_ERROR` with the message saved. Gates still run once so the record
  shows the state of the workspace.
- The feedback passed to `resume` is `Verdict.feedback()` and nothing else.
- `record.json` is written even when the trial ends by exception.

**`harness.backends`**

- `load_backend(name: str, **options) -> Backend` imports
  `harness.backends.<name>` and calls its `create(**options)`. Phases 5 and 6
  each add one module and do not edit a shared registry.
- `scripted`: a backend for tests and demos. `create(steps=[...])` where each
  step is the name of an overlay directory of the task (`oracle`, `planted`) or
  `noop`; `start` applies the first, each `resume` the next.

**CLI**

- `harness tasks list` and `harness tasks validate [<task_dir> | --all] [--runner docker]`.
  Exit 0 when all are valid, 1 when one is invalid, 2 on infrastructure error.
- `harness run <task_dir> --backend <name> [--model M] [--out runs/] [--runner docker] [--option k=v]`.
  Prints the outcome, rounds, and the path of the record. Exit 0 resolved, 1 not, 2 infra error.

**`docs/TASKS.md`**: how to write a task, how to choose a planted bug, how to
check that the instruction is sufficient, and the rule that a task whose oracle
is not the only reasonable behaviour needs a tighter instruction.

## Out of scope

Real backends, statistics, running several trials.

## Acceptance

- [CI] The five commands in AGENTS.md pass.
- [CI] `uv run harness tasks validate --all --runner docker` exits 0 (the
  `integration` job runs it).
- [CI] Each validation rule has a test with a deliberately broken fixture task:
  oracle that fails, repo that passes, planted caught by `tests`, planted that
  passes everything.
- [CI] `run_trial` with `scripted` steps `[planted, oracle]`: outcome
  `RESOLVED`, 2 rounds, `first_failed_gate` equals the task's
  `planted.fails_at`, and the feedback given to `resume` contains the counterexample.
- [CI] `[planted, planted, planted]` with `max_gate_rounds=3`: `FAILED`, 3 rounds, exactly 2 resumes.
- [CI] `[oracle]`: `RESOLVED`, 1 round, 0 resumes.
- [CI] A backend that raises: `INFRA_ERROR`, and `record.json` exists and loads.
- [CI] A fake backend records every argument it receives; a test asserts no
  argument or file given to it contains the path or content of `hidden/`.
- [CI] `read_record(write_record(r)) == r` for a record with two rounds.
- [CI] The trial-loop tests run with `LocalRunner` and the phase 1 fixture
  (no Docker), so they also run on Windows.

## Prompt

```text
You are implementing phase 4 (Tasks and trial loop) of the repository `harness`.

Read these files completely before writing code: AGENTS.md,
docs/ARCHITECTURE.md, docs/phases/README.md, docs/phases/STATUS.md,
docs/phases/04-tasks-and-trial-loop.md, src/harness/contracts.py, and the
fixture task tests/fixtures/tasks/02-truncate as the model of a task.

Build exactly what the spec says, on a branch named
phase/04-tasks-and-trial-loop. Change only the paths under "Allowed paths". Do
not edit guarded files.

Work in this order: 1. records.py. 2. backends/__init__.py and scripted.py.
3. trial.py with tests on the fixture task and LocalRunner. 4. validate.py with
broken fixture tasks. 5. The three tasks, one at a time: write the instruction,
the oracle, the hidden gates, then the planted bug, and run
`harness tasks validate` on it before starting the next. 6. CLI. 7. docs/TASKS.md.

Things that are easy to get wrong:
- An instruction that leaves behaviour open makes the hidden gates unfair.
  For every property, find the sentence of the instruction that implies it.
- A planted bug must be one a competent programmer could write, and the
  example tests must not catch it. Check both by running the gates.
- The backend must never receive anything from hidden/. Write that test early.
- Count rounds exactly as the spec says.

When every [CI] acceptance item passes and the five commands in AGENTS.md pass,
update docs/phases/STATUS.md, open a pull request with the template, and finish
with the report format from AGENTS.md. State what you did not verify.
```
