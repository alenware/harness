# Phase 7: Eval and report

## Goal

Run task × backend × trial, and turn the records into a Markdown report with
success rates, their uncertainty, a paired comparison of the backends, and cost.

## Preceded by

Phases 5 and 6.

## Allowed paths

```
src/harness/eval/**
src/harness/cli.py                  (`eval` and `report` subcommands only)
tests/eval/**
docs/EVAL.md
docs/phases/STATUS.md
```

## Spec

**Runner** (`eval/runner.py`)

```
harness eval --tasks <dir or ids> --backends native,opencode --trials K
             --out runs/<run-id> [--jobs N] [--runner docker]
             [--option backend.key=value] [--max-total-cost USD]
```

- One trial is `run_trial` into `runs/<run-id>/<task>/<backend>/trial-<n>/`.
- Resumable: a trial whose `record.json` exists and loads is skipped. Running
  the same command again finishes what is missing.
- `INFRA_ERROR` trials are retried once. If still an error, they stay as such.
- `--jobs` runs trials in parallel with threads. Records are identical in
  content to a `--jobs 1` run, apart from timings.
- `--max-total-cost`: before each trial, stop starting new ones if the cost so
  far passes the limit, and say so. Trials with `Usage.known == False` count as
  0 and the report says the cost is incomplete.
- A `manifest.json` in the run directory records the command, the task ids and
  their content hashes, backends, models, trials, the harness version and the
  git commit. `harness report` refuses to mix records whose task hash differs
  from the manifest.

**Statistics** (`eval/stats.py`). Pure functions, standard library only.

- `wilson_interval(successes, n, z=1.96)`: the 95 % Wilson score interval.
- `pass_at_1`: share of trials resolved, per backend, over all tasks.
- `pass_hat_k`: share of tasks whose every one of the K trials resolved.
- `paired_difference(a, b, seed)`: per task, the difference of resolve rates
  between two backends; the mean, and a 95 % bootstrap interval over tasks
  (10 000 resamples, seeded, so it repeats).
- `cost_per_resolved`: total cost divided by resolved trials; `None` when none resolved.
- `deep_gate_catches`: share of first submissions that passed `tests` and were
  stopped by `properties` or `fuzz` (from `RunRecord.first_failed_gate`). This
  is the number the project exists to show.
- `INFRA_ERROR` trials are left out of every rate and counted separately.

**Report** (`eval/report.py`): `harness report runs/<run-id> [-o report.md]`
writes Markdown with: the setup (from the manifest); a table per backend
(trials, resolved, pass@1 with interval, pass^k, mean rounds, mean steps, cost
per resolved); the paired difference with its interval and one plain sentence
on whether the interval includes zero; a table of first-failure gates per
backend; the deep-gate catch rate; a per-task table; the infra errors; and a
"Limits" section that states the number of tasks and trials and that small
samples give wide intervals. No claim that one backend is better when the
interval of the difference includes zero.

**`docs/EVAL.md`**: how to run an eval, how to read each number, and what the
numbers cannot tell.

## Out of scope

Charts, a web page, comparing models (only backends), LLM-based grading.

## Acceptance

- [CI] The five commands in AGENTS.md pass.
- [CI] `wilson_interval(8, 10)` is `(0.490, 0.943)` to three decimals;
  `wilson_interval(0, 10)` has lower bound 0; `n = 0` raises `ValueError`.
- [CI] `pass_hat_k`, `paired_difference` and `deep_gate_catches` are tested on
  small hand-built record sets with the expected values written in the test.
- [CI] `paired_difference` gives the same interval twice with the same seed.
- [CI] An eval over the fixture task with two `scripted` backends configured
  differently (one `[oracle]`, one `[planted, oracle]`), 2 trials each, with
  `LocalRunner`: 4 records, a manifest, and a report that contains every
  section listed above.
- [CI] Deleting one `record.json` and running the same command again runs
  exactly one trial.
- [CI] A backend that fails once and then works is retried and ends resolved; a
  backend that always raises ends as `INFRA_ERROR` and is not in the rates.
- [CI] `--max-total-cost` stops new trials once the limit is passed.
- [CI] `harness report` on records whose task hash differs from the manifest exits 2.
- [CI] The report for a difference whose interval includes zero does not
  contain the words "better" or "outperforms".

## Prompt

```text
You are implementing phase 7 (Eval and report) of the repository `harness`.

Read these files completely before writing code: AGENTS.md,
docs/ARCHITECTURE.md, docs/phases/README.md, docs/phases/STATUS.md,
docs/phases/07-eval-and-report.md, src/harness/contracts.py,
src/harness/trial.py and src/harness/records.py.

Build exactly what the spec says, on a branch named phase/07-eval-and-report.
Change only the paths under "Allowed paths". Do not edit guarded files. Tests
use the `scripted` backend and LocalRunner only: no model, no network.

Work in this order: 1. stats.py, test first, with the expected numbers computed
by hand and written in the tests. 2. runner.py with resume and retry.
3. The manifest and the hash check. 4. report.py. 5. CLI. 6. docs/EVAL.md.

Things that are easy to get wrong:
- Use the Wilson interval, not the normal approximation; with few trials the
  normal one gives bounds outside 0..1.
- pass^k is per task (all K trials resolved), not per trial.
- The comparison is paired by task. Do not compare two pooled rates.
- Infra errors are not failures of the agent. Keep them out of the rates and
  report how many there were.
- The report must not say more than the data supports.

When every [CI] acceptance item passes and the five commands in AGENTS.md pass,
update docs/phases/STATUS.md, open a pull request with the template, and finish
with the report format from AGENTS.md. State what you did not verify.
```
