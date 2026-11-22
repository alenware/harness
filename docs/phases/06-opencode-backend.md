# Phase 6: opencode backend

## Goal

Run the same tasks through opencode without a human at the keyboard, under the
same trial loop and gates, usable as `--backend opencode`; plus a workspace
template that makes opencode respect protected files.

## Preceded by

Phase 4. Can be built at the same time as phase 5.

## Allowed paths

```
src/harness/backends/opencode.py
src/harness/opencode_events.py
src/harness/mcp_server.py
opencode/**                         (the workspace template)
tests/test_opencode_backend.py  tests/test_opencode_events.py  tests/test_mcp_server.py
tests/fixtures/opencode/**
pyproject.toml  uv.lock             (add `mcp` only)
docs/opencode-notes.md              (answers to the open items)
docs/OPENCODE.md
docs/phases/STATUS.md
```

## Spec

**Step 0, the spike. Needs the human, because it calls a real model.** Before
the backend is written, the eight open items at the end of
[docs/opencode-notes.md](../opencode-notes.md) are answered by running opencode
on a throwaway directory. The human runs the commands the builder provides and
gives back the output files; the builder must not read `~/.config/opencode` or
any key. Results go into `docs/opencode-notes.md` (move each item from "Not
verified" to "Checked", with the version of opencode), and a real
`--format json` output and a real `session export` are saved, with any secret
removed, under `tests/fixtures/opencode/`. The rest of the phase is built
against those recordings, not against assumptions.

**Template** (`opencode/`), copied into the workspace before the first turn:

- `opencode.jsonc`, rendered from `opencode.template.jsonc`: one
  `{"action": "edit", "resource": "<glob>", "effect": "deny"}` rule for each
  glob in `task.protected` and for `.harness/**`, after a general allow for
  `edit` and `shell`, so the denies win (the last match wins). The MCP server
  entry is present with `"disabled": true`.
- `.opencode/agents/builder.md`: primary agent, `steps` from the budget, a
  system prompt with the same workspace rules as the native loop.
- No plugin is required. If the spike shows a v2 plugin can deny a tool call,
  add `.opencode/plugins/protect.ts` as a second layer; if not, write that in
  OPENCODE.md and do not add it.
- Template files must not collide with task files. If the task's `repo/` has an
  `AGENTS.md` or `opencode.jsonc`, the backend stops with a clear error.
- The template files are added to the protected set for the trial, and are not
  part of what the `types` gate checks.

**Events** (`opencode_events.py`): parse the `--format json` stream into typed
events, and extract the session id, the token and cost totals, and whether the
turn ended normally. Unknown event types are kept as raw and never crash the parser.

**Backend** (`backends/opencode.py`)

```python
create(executable="opencode", model=None, agent="builder", **options) -> OpencodeBackend
```

- `start`: render the template into the workspace, then run
  `[executable, "run", "--standalone", "--auto", "--format", "json",
  "--agent", agent, "--model", model, instruction]` with `cwd=workspace`.
  `model` comes from the option or `HARNESS_OPENCODE_MODEL`.
- `resume`: the same with `--session <id>` and the feedback as the message.
- The process gets a timeout from the remaining budget. On timeout the whole
  process tree is killed and the turn is `TIME_LIMIT`. `opencode run` can wait
  for ever on background jobs, so this timeout is not optional.
- stdout is written line by line to `trajectory.jsonl` as it arrives. After the
  turn, `opencode session export` is saved next to it when it works; failure to
  export is a warning in the record, not an error.
- Stop reason: `DONE` for a normal end, `STEP_LIMIT` when the events show the
  step limit, `ERROR` for a non-zero exit with the last stderr lines in `Turn.error`.
- `Usage` comes from the events; if tokens or cost are not there, `known=False`.
- The process inherits the user's environment (opencode needs its own
  configuration and login). It runs on the host, not in the gates container.
  State this limit in OPENCODE.md: opencode's `shell` tool is not sandboxed by
  the harness; gates still run in Docker.

**MCP server** (`mcp_server.py`, for interactive use only, disabled in trials):
a stdio server with the official `mcp` package and one tool `run_gates`. It
runs the checks that need nothing hidden on the current directory: the
`protected` gate when a `task.toml` is given by `HARNESS_TASK`, the `types`
gate, and the visible `tests/` with pytest, and returns `Verdict.feedback()` or
"all visible gates pass". It never reads `hidden/`.

**`docs/OPENCODE.md`**: how the backend works, how to use the template by hand
in a project, the limits, and the versions tested.

## Out of scope

Running opencode in a container, the HTTP API of `opencode serve`, custom
opencode tools, changing the user's global opencode configuration.

## Acceptance

- [manual] The spike is done: no item is left under "Not verified" without
  either an answer or a note saying it could not be determined and why.
- [CI] The five commands in AGENTS.md pass. No test runs the real opencode.
- [CI] The event parser is tested on the recorded real output: session id,
  totals and end of turn are extracted; a line of unknown type and a line of
  invalid JSON do not crash it.
- [CI] A fake executable (a Python script in `tests/fixtures/opencode/` that
  accepts the same flags, replays recorded events, and edits the workspace) is
  used to test `start` and `resume`: the argv is exactly as specified, `resume`
  passes `--session` with the id from `start`, and the feedback is the message.
- [CI] Through `run_trial` with the fake executable: wrong fix first, then
  right after feedback: `RESOLVED` in 2 rounds.
- [CI] A fake executable that never exits is killed at the timeout with its
  children, and the turn is `TIME_LIMIT`.
- [CI] A fake that exits non-zero gives `StopReason.ERROR` with stderr in `Turn.error`.
- [CI] The rendered `opencode.jsonc` parses, has one deny rule per protected
  glob placed after the allow rules, and has the MCP server disabled.
- [CI] A task whose `repo/` contains `AGENTS.md` makes `start` fail with a clear message.
- [CI] `mcp_server`: an in-process client lists `run_gates`, calls it on the
  fixture workspace, and gets a pass on the oracle and feedback on a type error.
- [manual] With the human's opencode:
  `uv run harness run tasks/01-truncate-utf8 --backend opencode --runner docker`
  ends with an outcome and a trajectory.
- [manual] In an interactive opencode session started in a rendered workspace,
  asking it to edit a protected test file is refused.

## Prompt

```text
You are implementing phase 6 (opencode backend) of the repository `harness`.

Read these files completely before writing code: AGENTS.md,
docs/ARCHITECTURE.md, docs/opencode-notes.md, docs/phases/README.md,
docs/phases/STATUS.md, docs/phases/06-opencode-backend.md,
src/harness/contracts.py, src/harness/trial.py and
src/harness/backends/scripted.py.

Build exactly what the spec says, on a branch named phase/06-opencode-backend.
Change only the paths under "Allowed paths". Do not edit guarded files. Another
agent may be building phase 5 at the same time: do not touch
src/harness/backends/__init__.py or src/harness/cli.py.

Start with step 0. Your knowledge of opencode is probably about version 1, and
version 2 renamed most of the configuration: trust docs/opencode-notes.md and
the current documentation at https://opencode.ai/docs over your memory. Write a
short list of exact commands for the human to run in an empty directory to
answer the eight open items, ask for the output files, and wait. Do not read
~/.config/opencode and do not ask for any key. If the human is not available,
build everything that does not depend on the answers, mark the rest clearly,
and stop.

Then work in this order: 1. opencode_events.py on the recordings. 2. The fake
executable. 3. The template and its rendering. 4. backends/opencode.py.
5. mcp_server.py. 6. docs/OPENCODE.md.

Things that are easy to get wrong:
- Using v1 names: it is `permissions` (a list), `agents`, `steps`, `mcp.servers`.
- In `permissions` the last matching rule wins: deny rules go last.
- `opencode run` may never exit. Always run it with a timeout and kill the tree.
- Never invent the event schema. If a field is not in the recording, treat it
  as unknown and set Usage.known to False.

When every [CI] acceptance item passes and the five commands in AGENTS.md pass,
update docs/phases/STATUS.md, open a pull request with the template, and finish
with the report format from AGENTS.md. List the [manual] items as pending.
```
