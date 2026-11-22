# Phase 8: Ten tasks, pilot, publication

## Goal

Ten valid tasks, a small paid pilot that produces a real report, and a README
that lets a stranger understand and reproduce the project.

## Preceded by

Phase 7.

## Allowed paths

```
tasks/04-*/** ... tasks/10-*/**
README.md
docs/RESULTS.md  docs/LIMITATIONS.md
results/pilot/**                    (the report and manifest, not the workspaces)
docs/phases/STATUS.md
```

## Spec

**Seven more tasks**, same layout and rules as phase 4 and docs/TASKS.md.
Suggested: `04-semver-compare`, `05-csv-line` (quoted fields), `06-base64url`,
`07-ini-parser`, `08-interval-merge`, `09-json-pointer`, `10-varint-codec`.
Across the ten tasks, at least three planted bugs are caught by `properties`
and at least three only by `fuzz`. No task needs a third-party package.

**Pilot. Paid, so the human starts it.** The builder prepares the exact command
and an upper bound for the cost, and stops:

```
uv run harness eval --tasks 01-truncate-utf8,02-rle-codec,03-query-string \
    --backends native,opencode --trials 2 --out runs/pilot --runner docker \
    --max-total-cost <limit set by the human>
uv run harness report runs/pilot -o results/pilot/report.md
```

After the pilot the builder writes in STATUS.md the measured cost per trial for
each backend and the estimate for a full run (10 tasks × 2 backends × 5
trials). The full run is not part of this phase and needs a new decision by the human.

**README.md**, for a reader who knows Python and nothing about this project:

1. What it is, in three sentences, and the diagram of the loop.
2. One worked example: a task, the planted bug, the counterexample the fuzz gate returns.
3. Quick start: install, build the image, validate the tasks, run one trial
   with the `scripted` backend (no key needed).
4. How to run it with a real model, native and opencode.
5. Results of the pilot with the intervals, linked to `docs/RESULTS.md`.
6. Design decisions and limits, linked to `docs/ARCHITECTURE.md` and `docs/LIMITATIONS.md`.

**`docs/LIMITATIONS.md`**: stated plainly: small task set written by the
author; Python only; opencode's shell is not sandboxed; hidden tests can still
be incomplete; a pilot of this size cannot rank backends; fuzzing with a fixed
budget misses deep bugs.

Every number in the README comes from `results/pilot/report.md`. No number is
written by hand.

## Out of scope

The full paid run, new gates (mutation testing), other languages, making the
repository public (the human decides and does it).

## Acceptance

- [CI] The five commands in AGENTS.md pass.
- [CI] `uv run harness tasks validate --all --runner docker` exits 0 with ten tasks.
- [CI] A test counts, from the `task.toml` files, at least three tasks with
  `planted.fails_at = "properties"` and three with `"fuzz"`.
- [CI] Every command in the README quick start is run by a test or by the
  `integration` job on a clean checkout (the scripted trial included).
- [CI] No file under `results/` or the README contains a key, a token, a home
  directory path or a private endpoint (a test greps for the patterns).
- [manual] The pilot ran and `results/pilot/report.md` exists with all sections.
- [manual] The human read the README from top to bottom on a clean clone and
  the quick start worked without help.
- [manual] The cost estimate for a full run is in STATUS.md.

## Prompt

```text
You are implementing phase 8 (Ten tasks, pilot, publication) of the repository `harness`.

Read these files completely before writing code: AGENTS.md,
docs/ARCHITECTURE.md, docs/TASKS.md, docs/EVAL.md, docs/phases/README.md,
docs/phases/STATUS.md, docs/phases/08-tasks-pilot-publication.md, and the three
existing tasks under tasks/ as the model to follow.

Build exactly what the spec says, on a branch named
phase/08-tasks-pilot-publication. Change only the paths under "Allowed paths".
Do not edit guarded files.

Work in this order: 1. The seven tasks, one at a time; run
`uv run harness tasks validate <task> --runner docker` on each before starting
the next. 2. The test that counts planted-bug gates. 3. Prepare the pilot
command and a cost bound from the per-trial numbers in STATUS.md, then stop and
hand it to the human: you must not start a paid run. 4. When the human gives
you runs/pilot, generate the report, then write README.md, docs/RESULTS.md and
docs/LIMITATIONS.md from it.

Things that are easy to get wrong:
- Tasks that are too easy make every number 100 % and show nothing. Each task
  needs at least one edge case that a quick solution misses.
- Do not write a result you did not measure. Every number is copied from the report.
- Do not claim one backend is better if the interval of the difference includes zero.
- Write for a reader with no context: define a term the first time you use it.

When every [CI] acceptance item passes and the five commands in AGENTS.md pass,
update docs/phases/STATUS.md, open a pull request with the template, and finish
with the report format from AGENTS.md. List the [manual] items as pending.
```
