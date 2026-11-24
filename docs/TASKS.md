# Writing tasks

Each task lives in its own directory under `tasks/<NN>-<short-name>/` and is
judged by the same five deterministic gates (`protected`, `tests`, `types`,
`properties`, `fuzz`). This guide explains how to author a task that is fair,
repeatable, and genuinely tests what the gates are built to catch.

## Directory layout

```
tasks/NN-short-name/
├── task.toml
├── instruction.md        specification shown to the agent
├── repo/                 starting workspace copied for every trial
│   ├── pyproject.toml    sets pythonpath = ["src"] for pytest
│   ├── src/<pkg>/        stub raising NotImplementedError
│   └── tests/            2-3 visible example tests (protected)
├── oracle/               reference solution overlaid on repo/
├── planted/              realistic buggy solution overlaid on repo/
└── hidden/
    ├── tests/            hidden unit tests (pytest)
    ├── properties/       hidden Hypothesis properties (pytest)
    └── fuzz/             hidden Atheris fuzz targets (one target per file)
```

Keep tasks pure Python with no external runtime dependencies. Every path listed
in `[workspace].protected` (by default `["tests/**", "pyproject.toml"]`) is
checked byte-for-byte against `repo/` by the `protected` gate.

## Writing a sufficient `instruction.md`

**Rule: if the oracle is not the only reasonable behaviour permitted by
`instruction.md`, tighten the instruction before adding the task.**

An agent never sees `hidden/`. If a hidden test, property, or fuzz target
asserts a behaviour that the instruction left open, the gate is unfair: a
careful, competent programmer could fail it while obeying every word of the
prompt.

Check every item before finalizing a task:

1. **Trace every hidden assertion back to a sentence in `instruction.md`.**
   For every property in `hidden/properties/` and every check in
   `hidden/fuzz/`, point to the exact sentence in `instruction.md` that implies
   it. If you cannot point to one, either add the sentence to `instruction.md`
   or remove the assertion.
2. **Name exact module paths, function signatures, and types.** State the file
   path, re-exports, parameter and return types, and note that `mypy --strict`
   is enforced on `source_paths`.
3. **Name every edge case explicitly.** Examples:
   - Empty input (`""`, `b""`, `[]`).
   - Boundary numbers (`0`, negative values, `255` vs `256`).
   - Encoding details: code points vs grapheme clusters, uppercase vs lowercase
     hex, `+` as literal vs space, whether a leading `?` is stripped, non-ASCII
     handling, surrogate handling.
   - Canonical representation rules (when multiple valid encodings exist,
     state which one `encode`/`build` must emit and which ones `decode`/`parse`
     must accept).
4. **Name the exact error type for malformed input.** State when `ValueError`
   (or another specific exception) must be raised, and state that no other
   exception type may escape on malformed input.
5. **Do not leak hidden test names or internal harness details.** Keep
   `instruction.md` a clean engineering specification.

## Choosing a planted bug

`planted/` proves that the stronger gates (`properties` and `fuzz`) actually
add signal beyond unit tests.

A good planted bug has three properties:

1. **Believable.** It must be a mistake a competent programmer or coding model
   could genuinely write — not a synthetic `if x == MAGIC:` backdoor.
   Examples from the built-in tasks:
   - `01-truncate-utf8` (`properties`): a fast path checking `len(text) <= max_bytes`
     (character count) instead of `len(encoded) <= max_bytes` (UTF-8 byte count).
   - `02-rle-codec` (`properties`): a truthiness check `if current:` instead of
     `if current is not None:`, silently dropping non-trailing runs of `0x00`.
   - `03-query-string` (`fuzz`): parsing `%XX` with `int(hex_part, 16)`, which
     accepts Python integer syntax such as `%+1`, `% 1`, and `%_1` instead of
     strictly two ASCII hex digits.
2. **Undetected by example and hidden unit tests.** Both `repo/tests/` and
   `hidden/tests/` (and `types`) must pass on `planted/`. Never weaken
   `hidden/tests/` into a trivial stub just to let a bad bug through; instead,
   choose a bug that naturally sits in the blind spot of hand-written examples.
3. **Caught at `planted.fails_at` with a counterexample.** The bug must fail
   deterministically at the exact gate named in `task.toml` under
   `[planted].fails_at`, producing a non-empty counterexample. When targeting
   `fuzz`, verify that the bug passes `properties` under the configured
   `max_examples` and is reliably discovered within `[gates.fuzz].runs` and
   `[gates.fuzz].max_seconds` at `[gates.fuzz].seed`.

## Validating a task

Run the validator in the Linux gates container before committing:

```bash
uv run harness tasks validate tasks/<task-id> --runner docker
```

Or validate every task in the repository:

```bash
uv run harness tasks validate --all --runner docker
```

Validation creates a fresh workspace for each check and requires all three to
pass with no `Status.ERROR` anywhere:

1. **Oracle**: `repo/` + `oracle/` passes every gate in `gates.order`.
2. **Repo**: untouched `repo/` fails (the stub must not pass).
3. **Planted**: `repo/` + `planted/` passes `tests` and fails at the exact gate
   named by `planted.fails_at` with a non-empty counterexample.

Also check repeatability by running validation twice: fixed seeds for
Hypothesis and Atheris must produce the same result each time.
