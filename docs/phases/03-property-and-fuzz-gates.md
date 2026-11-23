# Phase 3: Property and fuzz gates

## Goal

The two gates that find bugs the tests miss: Hypothesis properties with a fixed
profile, and Atheris fuzzing with a fixed budget, both returning a small
counterexample the agent can act on.

## Preceded by

Phases 1 and 2.

## Allowed paths

```
src/harness/gates/properties.py
src/harness/gates/fuzz.py
src/harness/gates/pipeline.py       (two registry entries only)
src/harness/gates/__init__.py       (re-export PropertiesGate and FuzzGate)
src/harness/cli.py                  (`--runner docker` for `gate`, if phase 2 left it)
tests/gates/test_properties_gate.py  tests/gates/test_fuzz_gate.py
tests/gates/test_pipeline.py        (update unregistered-gate assertion)
tests/gates/test_gate_cli.py        (update for registered gates and --runner docker)
tests/fixtures/tasks/02-truncate/**
docs/phases/STATUS.md
```

## Spec

**Fixture task** `tests/fixtures/tasks/02-truncate/`: a function
`truncate(text: str, max_bytes: int) -> str` that returns the longest prefix of
`text` whose UTF-8 encoding fits in `max_bytes`. It has:

- `oracle/`: correct.
- `planted/`: cuts the encoded bytes and decodes with `errors="ignore"` for
  inputs up to some length but mishandles one class of input (for example it
  slices by characters when `max_bytes` is larger than 64). It must pass
  `hidden/tests` and fail a property and the fuzz target.
- `hidden/tests/`: a few example tests, ASCII only, so the planted bug survives.
- `hidden/properties/test_props.py`: properties (result is a prefix, encoded
  length fits, result is maximal).
- `hidden/fuzz/fuzz_truncate.py`: an Atheris target.

**Fuzz target convention.** A target is a script. The property is written once
with Hypothesis and reused:

```python
import sys
import atheris

with atheris.instrument_imports():
    from mypkg import truncate
from test_props import test_fits  # a @given test; the gate adds properties/ to sys.path

if __name__ == "__main__":
    atheris.Setup(sys.argv, test_fits.hypothesis.fuzz_one_input)
    atheris.Fuzz()
```

A target may also be a plain `TestOneInput(data: bytes)` function. Both must work.

**`PropertiesGate`** (`properties`)

- Copies `hidden/properties` with `hidden_copy` to `.harness/hidden_properties`
  and writes a `conftest.py` there that registers and loads a Hypothesis
  profile: `max_examples=task.property_examples`, `derandomize=True`,
  `database=None`, `deadline=None`, `print_blob=False`. `task.property_seed`
  is applied with `--hypothesis-seed` only if `derandomize` is turned off by
  the task; with `derandomize=True` runs repeat without it. Document the choice
  in the module docstring.
- Runs pytest as in the tests gate. Exit 0 PASS, exit 1 FAIL, other ERROR.
- `counterexample`: the `Falsifying example: ...` block Hypothesis prints (the
  call with its arguments), up to 1 000 characters. `feedback`: the assertion
  message line and one sentence telling the agent to make the function correct
  for that input and not to special-case it. No hidden source.
- Missing `hidden/properties` is ERROR.

**`FuzzGate`** (`fuzz`)

- Copies `hidden/fuzz` and `hidden/properties` (targets may import them).
- For each `*.py` target, sorted by name, runs
  `python <target> -runs=<task.fuzz_runs> -max_total_time=<task.fuzz_max_seconds>
  -seed=<task.fuzz_seed> -timeout=5 -rss_limit_mb=768
  -artifact_prefix=.harness/fuzz-artifacts/ -print_final_stats=1`
  with a runner timeout of `fuzz_max_seconds + 30`.
- Exit 0 and no artifact: that target passed. A `crash-*`, `timeout-*` or
  `oom-*` artifact: FAIL. A non-zero exit with no artifact, or an import error
  of the *target itself*, is ERROR; an import error of the code under test is FAIL.
- Minimization: try once to shrink the crashing input with libFuzzer's
  `-minimize_crash=1` under a 10 s cap. If Atheris does not support it or it
  fails, keep the original input. Record in STATUS.md which happened.
- `counterexample`: the input as a Python bytes literal (`repr`), cut at 512
  bytes with the total length stated, and when the bytes decode as UTF-8, the
  text too. `feedback`: the exception type and message (last traceback line
  only) and the same sentence as above. Traceback frames go to `detail`.
- `summary` includes the number of runs done (from the final stats) so a human
  can see the budget was spent.
- Artifacts are copied to `detail` (as repr) and the `.harness/` directory is
  removed afterwards.

**Repeatability.** Two runs of each gate on the same workspace give the same
status and the same counterexample. If Atheris is not repeatable with a fixed
seed and `-runs`, say so in STATUS.md and make the test assert status only.

**Pipeline.** Register both gates. `harness gate ... --runner docker` now runs
all five.

## Out of scope

Real tasks under `tasks/`, the trial loop, corpus management across runs,
coverage reports, mutation testing.

## Acceptance

All gate runs here use `DockerRunner` and are marked `docker`.

- [CI] The five commands in AGENTS.md pass.
- [CI] Oracle overlay on the fixture: all five gates PASS.
- [CI] Planted overlay: `tests` and `types` PASS, `properties` FAILS, and the
  counterexample contains a non-ASCII argument.
- [CI] Planted overlay with `gate_order` set to skip `properties`: `fuzz` FAILS,
  the counterexample is a bytes literal, and the summary states the runs done.
- [CI] The marker-string test from phase 1, repeated for both new gates: text
  placed in a hidden property and in a hidden fuzz target never appears in
  `summary`, `feedback` or `counterexample`.
- [CI] A fuzz target with a syntax error gives ERROR, not FAIL.
- [CI] A fuzz target that loops forever gives FAIL through a `timeout-*`
  artifact or ERROR through the runner timeout, in under `fuzz_max_seconds + 40` s. The test states which.
- [CI] `.harness/` does not exist in the workspace after either gate, pass or fail.
- [CI] Running the properties gate twice on the planted overlay gives an identical counterexample.
- [CI] Parsing of Hypothesis and libFuzzer output is unit-tested on recorded
  output samples, without Docker, so it also runs on Windows.

## Prompt

```text
You are implementing phase 3 (Property and fuzz gates) of the repository `harness`.

Read these files completely before writing code: AGENTS.md,
docs/ARCHITECTURE.md, docs/phases/README.md, docs/phases/STATUS.md (the notes
of phases 1 and 2), docs/phases/03-property-and-fuzz-gates.md,
src/harness/contracts.py, and the existing gates in src/harness/gates/.

Build exactly what the spec says, on a branch named
phase/03-property-and-fuzz-gates. Change only the paths under "Allowed paths".
Follow the patterns of the existing gates: same result fields, same caps, same
use of hidden_copy. Do not edit guarded files.

Start by building the image (`uv run harness image build`) and running an
Atheris target by hand inside it, so you see real libFuzzer and Hypothesis
output before writing a parser. Save those outputs as test samples.

Work in this order: 1. The fixture task; check by hand that the planted bug
passes the hidden tests. 2. Output parsers with unit tests on the samples.
3. PropertiesGate. 4. FuzzGate. 5. Minimization, with the fallback.
6. Registry entries.

Things that are easy to get wrong:
- A planted bug that the example tests also catch proves nothing. Verify the
  tests gate passes on it.
- A broken fuzz target is ERROR (the harness is wrong); a crash in the code
  under test is FAIL (the submission is wrong). Keep them apart.
- Tracebacks contain hidden source lines. Only the last line may reach the agent.
- Do not weaken a repeatability assertion without writing why in STATUS.md.

When every [CI] acceptance item passes and the five commands in AGENTS.md pass,
update docs/phases/STATUS.md, open a pull request with the template, and finish
with the report format from AGENTS.md. State what you did not verify.
```
