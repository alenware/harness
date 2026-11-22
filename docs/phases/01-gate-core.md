# Phase 1: Gate core

## Goal

Load a task, run the three gates that need no special tooling (`protected`,
`tests`, `types`) in order, and expose them as `harness gate`.

## Preceded by

Phase 0. Can be built at the same time as phase 2.

## Allowed paths

```
src/harness/tasks.py
src/harness/workspace.py
src/harness/runners/__init__.py
src/harness/runners/local.py
src/harness/gates/__init__.py
src/harness/gates/pipeline.py
src/harness/gates/protected.py
src/harness/gates/hidden_tests.py
src/harness/gates/typecheck.py
src/harness/cli.py                 (add the `gate` subcommand only)
tests/test_tasks.py  tests/test_workspace.py  tests/test_local_runner.py
tests/gates/**
tests/fixtures/tasks/**
pyproject.toml  uv.lock            (dev dependencies only, if needed)
docs/phases/STATUS.md
```

## Spec

**`harness.tasks`**

- `load_task(path: Path) -> Task` reads `task.toml` (schema in
  docs/ARCHITECTURE.md) with `tomllib` and `instruction.md`.
- Missing keys take the defaults of `contracts.Task` and `contracts.Budget`.
- Raise `TaskError` (a `ValueError`) with the file and the key in the message
  when: `task.toml` or `instruction.md` or `repo/` is missing, `id` is missing
  or differs from the directory name, a key has the wrong type, a gate name in
  `gates.order` is unknown, or `planted.fails_at` is not in `gates.order`.

**`harness.workspace`**

- `create_workspace(task: Task, dest: Path) -> Path` copies `task.repo_dir` to
  `dest` (which must not exist) and returns it.
- `apply_overlay(workspace: Path, overlay: Path) -> None` copies every file of
  `overlay` over the workspace, creating directories.
- `hidden_copy(src: Path, workspace: Path, name: str)` is a context manager that
  copies `src` to `<workspace>/.harness/<name>`, yields that path, and removes
  it on exit, also when the body raises.

**`harness.runners.local.LocalRunner(workspace: Path)`**

- Implements `contracts.Runner` with `subprocess`. No shell.
- `cwd` is resolved against the workspace; a `cwd` that leaves it raises `ValueError`.
- On timeout kill the whole process tree (Windows and Linux) and return
  `timed_out=True` with `exit_code=-1`.
- stdout and stderr are decoded as UTF-8 with `errors="replace"` and each capped
  at 200 000 characters (keep the head and the tail, mark the cut).
- `env` is merged over a minimal environment (`PATH`, `SYSTEMROOT`, `TEMP`,
  `TMP`, `HOME`, `USERPROFILE`, `PYTHONIOENCODING=utf-8`). The parent's other
  variables are not passed, so API keys cannot leak into a command.

**Gates.** Each is a class with `name` and `run(ctx) -> GateResult`.

- `ProtectedGate` (`protected`): for every file matching a glob of
  `task.protected` in the workspace or in `task.repo_dir`, the bytes must be
  equal in both. Report changed, deleted and added files by path. No runner call.
- `HiddenTestsGate` (`tests`): copy `task.hidden_dir / "tests"` with
  `hidden_copy`, run `python -m pytest -q -p no:cacheprovider --tb=short -rf
  .harness/hidden_tests` through `ctx.runner` with a timeout. Exit 0 is PASS,
  exit 1 is FAIL, anything else (including "no tests collected" and a timeout)
  is ERROR. `feedback` is only the `FAILED <test id> - <message>` summary lines,
  at most 20 lines and 2 000 characters, with the `.harness/hidden_tests/`
  prefix removed. Everything else goes to `detail`.
- `TypecheckGate` (`types`): `python -m mypy --strict <source_paths>`. Exit 0
  PASS, exit 1 FAIL with the mypy error lines as feedback (same caps), other
  exits ERROR.
- A missing `hidden/tests` directory is ERROR, not PASS.

**`harness.gates.pipeline`**

- `REGISTRY: dict[str, type]` maps gate names to classes. Phase 3 adds two entries.
- `build_gates(task) -> list[Gate]` follows `task.gate_order`; a name that is
  not registered raises `KeyError` naming it.
- `run_gates(ctx, gates) -> Verdict` runs in order, stops at the first result
  that is not PASS, fills `duration_s`, and turns an exception raised by a gate
  into a `Status.ERROR` result with the traceback in `detail`.

**CLI**

`harness gate <workspace> --task <task_dir> [--runner local] [--json]`

- Prints one line per gate (`PASS tests 0.8s summary`) and then the feedback.
  With `--json` prints the verdict as JSON, `detail` included.
- Exit 0 when the verdict passed, 1 when a gate failed, 2 on ERROR or bad usage.
- `--runner` accepts only `local` in this phase. Phase 2 adds `docker`.
- Gates not registered yet (`properties`, `fuzz`) are skipped with a printed
  note in this phase only if `--only protected,tests,types` is passed; without
  `--only`, an unregistered gate is an error with exit 2.

**Fixture.** `tests/fixtures/tasks/01-sample/` is a complete small task (a
function `clamp(value, low, high)`), with `repo/`, `oracle/`, a wrong variant,
and `hidden/tests/`. Tests copy it to `tmp_path`.

## Out of scope

Docker, Hypothesis, Atheris, real tasks under `tasks/`, any backend.

## Acceptance

- [CI] The five commands in AGENTS.md pass on Windows and Linux.
- [CI] `load_task` on the fixture returns the expected `Task`; each error case
  listed above has a test that checks the message names the key.
- [CI] On the fixture: oracle overlay gives a passing verdict; untouched repo
  fails at `tests`; a type error fails at `types`; editing a protected file
  fails at `protected`, and `tests` did not run.
- [CI] After `HiddenTestsGate` runs, `<workspace>/.harness/hidden_tests` does
  not exist, also when the runner raises.
- [CI] A test puts a unique marker string in a hidden test body and asserts it
  appears in `detail` and in neither `summary`, `feedback` nor `counterexample`.
- [CI] `LocalRunner`: a command that sleeps past the timeout returns
  `timed_out=True` in under timeout + 5 s and leaves no child process; a
  variable set in the parent environment is not visible to the command.
- [CI] `harness gate` returns 0, 1 and 2 in the three situations; `--json`
  output parses and has one entry per gate that ran.

## Prompt

```text
You are implementing phase 1 (Gate core) of the repository `harness`.

Read these files completely before writing code: AGENTS.md,
docs/ARCHITECTURE.md, docs/phases/README.md, docs/phases/STATUS.md,
docs/phases/01-gate-core.md and src/harness/contracts.py.

Build exactly what docs/phases/01-gate-core.md specifies, on a branch named
phase/01-gate-core. Change only the paths under "Allowed paths". Do not edit
contracts.py or any other guarded file; if a contract does not fit, stop and
report it.

Work in this order and run the tests after each step:
1. tasks.py and the fixture task. 2. workspace.py. 3. LocalRunner.
4. The three gates. 5. pipeline.py. 6. The `gate` subcommand.

Things that are easy to get wrong:
- Hidden test source must never reach summary, feedback or counterexample.
  Write the marker-string test first.
- The hidden copy must be removed even when the gate fails or raises.
- Killing a timed-out process must kill its children, on Windows too.
- "No tests collected" and timeouts are ERROR, not FAIL and not PASS.

When every [CI] acceptance item passes and the five commands in AGENTS.md pass,
update docs/phases/STATUS.md, open a pull request with the template, and finish
with the report format from AGENTS.md. State what you did not verify.
```
